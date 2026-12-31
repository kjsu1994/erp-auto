from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import ctypes
import logging
import os
import secrets
import subprocess
from pathlib import Path
from typing import Any
import webbrowser

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.calculator import calculate_settlement
from core.credentials import (
    delete_credentials,
    get_credential_status,
    load_credentials,
    save_credentials,
)
from core.models import FillVoucherRequest, SettlementDraft
from core.paths import get_resource_root
from core.preferences import (
    load_preferences,
    remove_recent_project,
    resolve_output_dir,
    resolve_output_dir_with_fallback,
    save_preferences,
)
from core.version import APP_VERSION, GITHUB_REPO, check_github_latest_release
from erp.approval_workflow import TEMP_AUTO_PDF_DIR, save_and_prepare_approval
from erp.browser_manager import ErpBrowserManager
from erp.voucher_filler import (
    fill_voucher_in_context,
    inspect_context,
    prepare_new_voucher_in_context,
    save_probe_report,
)

STATIC_DIR = get_resource_root() / "web" / "static"

browser_mgr = ErpBrowserManager()
_PREVIEW_DOCS: dict[str, str] = {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    browser_mgr.close()


app = FastAPI(title="IMT 출장·외근 정산 및 ERP 자동화", lifespan=lifespan)


@app.middleware("http")
async def _no_cache_ui_assets(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/favicon.ico")
def favicon():
    return FileResponse(str(STATIC_DIR / "logo.ico"), media_type="image/x-icon")


@app.get("/api/preferences")
def api_get_preferences() -> dict[str, Any]:
    return {
        "app_version": APP_VERSION,
        "preferences": load_preferences(),
        "browser": browser_mgr.status(),
        "credentials": get_credential_status(),
    }


@app.get("/api/app/update-check")
def api_app_update_check() -> dict[str, Any]:
    return check_github_latest_release(timeout_sec=3.0)


@app.post("/api/app/open-url")
def api_app_open_url(payload: dict[str, Any]) -> dict[str, Any]:
    url = str(payload.get("url") or "").strip()
    allowed_github = f"https://github.com/{GITHUB_REPO}/"
    is_local_preview = url.startswith("http://127.0.0.1:") and "/api/pdf/preview-doc/" in url
    if not (url.startswith(allowed_github) or is_local_preview):
        raise HTTPException(status_code=400, detail="허용되지 않은 URL입니다.")
    webbrowser.open(url)
    return {"ok": True, "url": url}


@app.get("/api/credentials")
def api_get_credentials() -> dict[str, Any]:
    return get_credential_status()


@app.post("/api/credentials")
def api_save_credentials(payload: dict[str, Any]) -> dict[str, Any]:
    user_id = str(payload.get("user_id") or "")
    password = payload.get("password")
    password_str = str(password) if password is not None else None
    auto_login = bool(payload.get("auto_login", True))
    login_now = bool(payload.get("login_now", False))
    site = str(payload.get("site") or load_preferences().get("erp_site", "pms"))
    if site in ("pms", "mfg"):
        save_preferences({"erp_site": site})
    try:
        status = save_credentials(user_id=user_id, password=password_str, auto_login=auto_login)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    login_result = None
    if login_now:
        creds = load_credentials()
        if creds:
            login_result = browser_mgr.auto_login_and_open_voucher(
                site=site,
                user_id=creds["user_id"],
                password=creds["password"],
                focus_ui_after=True,
            )
    return {"ok": True, "credentials": status, "login_result": login_result}


@app.delete("/api/credentials")
def api_delete_credentials() -> dict[str, Any]:
    return {"ok": True, "credentials": delete_credentials()}


@app.post("/api/erp/auto-login")
def api_erp_auto_login(payload: dict[str, Any]) -> dict[str, Any]:
    creds = load_credentials()
    if not creds:
        raise HTTPException(status_code=400, detail="저장된 ERP 계정이 없습니다. 상단 '자동 로그인 설정'에서 ID/PW를 먼저 저장하세요.")
    site = str(payload.get("site") or load_preferences().get("erp_site", "pms"))
    return browser_mgr.auto_login_and_open_voucher(
        site=site,
        user_id=creds["user_id"],
        password=creds["password"],
        focus_ui_after=True,
    )


@app.post("/api/preferences")
def api_save_preferences(payload: dict[str, Any]) -> dict[str, Any]:
    return {"preferences": save_preferences(payload)}


@app.delete("/api/preferences/recent-projects")
def api_delete_recent_project(code: str = "") -> dict[str, Any]:
    return {"ok": True, "preferences": remove_recent_project(code)}


@app.post("/api/calculate")
def api_calculate(draft: SettlementDraft) -> dict[str, Any]:
    try:
        calc = calculate_settlement(draft)
        return calc.model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/import-excel")
async def api_import_excel(file: UploadFile = File(...)) -> dict[str, Any]:
    from core.excel_importer import import_excel_bytes

    raw = await file.read()
    prefs = load_preferences()
    try:
        draft = import_excel_bytes(raw, defaults=prefs)
        calc = calculate_settlement(draft)
        return {
            "draft": draft.model_dump(mode="json"),
            "calculation": calc.model_dump(mode="json"),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"엑셀을 불러오지 못했습니다: {exc}")


@app.post("/api/pdf/preview", response_class=HTMLResponse)
def api_pdf_preview(draft: SettlementDraft) -> str:
    from core.pdf_service import render_settlement_html

    calc = calculate_settlement(draft)
    return render_settlement_html(draft, calc)


@app.post("/api/pdf/preview-doc")
def api_pdf_preview_doc(draft: SettlementDraft, request: Request, native: bool = False) -> dict[str, Any]:
    from core.pdf_service import render_settlement_html

    calc = calculate_settlement(draft)
    html = render_settlement_html(draft, calc)
    token = secrets.token_urlsafe(8)
    _PREVIEW_DOCS[token] = html
    while len(_PREVIEW_DOCS) > 8:
        oldest = next(iter(_PREVIEW_DOCS))
        _PREVIEW_DOCS.pop(oldest, None)
    rel_url = f"/api/pdf/preview-doc/{token}"
    native_opened = False
    if native:
        base = str(request.base_url).rstrip("/")
        title = "출장정산서 양식 미리보기" if draft.kind == "business_trip" else "외근정산서 양식 미리보기"
        native_opened = browser_mgr.open_native_preview_url(f"{base}{rel_url}", title=title)
    return {
        "ok": True,
        "token": token,
        "url": rel_url,
        "html": html,
        "native_opened": native_opened,
    }


@app.get("/api/pdf/preview-doc/{token}", response_class=HTMLResponse)
def api_pdf_preview_doc_get(token: str) -> str:
    html = _PREVIEW_DOCS.get(token)
    if not html:
        raise HTTPException(status_code=404, detail="미리보기 문서를 찾을 수 없습니다. 다시 미리보기를 눌러주세요.")
    return html


@app.post("/api/pdf/generate")
async def api_pdf_generate(
    draft_json: str = Form(...),
    mode: str = Form("settlement"),
    output_dir: str = Form(""),
    prompt_save: bool = Form(False),
    files: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    try:
        from core.pdf_service import build_output_paths, merge_pdfs, render_settlement_html

        draft = SettlementDraft.model_validate_json(draft_json)
        calc = calculate_settlement(draft)
        prefs = save_preferences(
            {
                "erp_site": draft.erp_site,
                "employee_name": draft.employee_name,
                "employee_type": draft.employee_type,
                "department_name": draft.department_name,
                "account_class_mode": draft.account_class_mode,
                "fuel_type": draft.fuel_type,
                "fuel_unit_price": draft.fuel_unit_price,
                "project_code": draft.project_code,
                "project_name": draft.project_name,
                "output_dir": output_dir or None,
            }
        )
        target_dir, fallback_notice = resolve_output_dir_with_fallback(output_dir.strip() or prefs["output_dir"])
        html = render_settlement_html(draft, calc)
        settlement_pdf = await asyncio.to_thread(browser_mgr.render_pdf_bytes, html)

        attached_count = 0
        if mode == "bundle":
            attachments: list[tuple[str, bytes]] = []
            for upload in files:
                if upload.filename:
                    attachments.append((upload.filename, await upload.read()))
            pdf_bytes = await asyncio.to_thread(merge_pdfs, settlement_pdf, attachments)
            attached_count = len(attachments)
        else:
            pdf_bytes = settlement_pdf

        settlement_path, bundle_path = build_output_paths(draft, target_dir)
        default_path = bundle_path if mode == "bundle" else settlement_path

        dialog_shown = False
        result_path: Path | None = None
        if prompt_save:
            dialog_shown, chosen = await asyncio.to_thread(
                browser_mgr.prompt_save_pdf_path, target_dir, default_path.name
            )
            if dialog_shown:
                if chosen is None:
                    return {
                        "ok": True,
                        "cancelled": True,
                        "mode": mode,
                        "settlement_path": "",
                        "bundle_path": "",
                        "primary_path": "",
                        "output_dir": "",
                        "fallback_notice": "",
                        "attached_count": attached_count,
                        "total_amount": calc.total_amount,
                    }
                chosen.parent.mkdir(parents=True, exist_ok=True)
                chosen.write_bytes(pdf_bytes)
                result_path = chosen
                fallback_notice = ""
                save_preferences({"output_dir": str(chosen.parent)})

        if not dialog_shown:
            try:
                result_path = default_path
                result_path.write_bytes(pdf_bytes)
            except OSError as write_exc:
                logging.warning("Primary PDF write failed at %s: %s — retrying fallback dir", target_dir, write_exc)
                fb_dir, _ = resolve_output_dir_with_fallback(str(Path.home() / "Downloads"))
                settlement_path, bundle_path = build_output_paths(draft, fb_dir)
                result_path = bundle_path if mode == "bundle" else settlement_path
                result_path.write_bytes(pdf_bytes)
                fallback_notice = f"기본 폴더({target_dir}) 쓰기 실패로 {fb_dir}에 저장했습니다."

        assert result_path is not None
        return {
            "ok": True,
            "cancelled": False,
            "mode": mode,
            "settlement_path": str(result_path) if mode == "settlement" else "",
            "bundle_path": str(result_path) if mode == "bundle" else "",
            "primary_path": str(result_path),
            "output_dir": str(result_path.parent),
            "fallback_notice": fallback_notice,
            "attached_count": attached_count,
            "total_amount": calc.total_amount,
        }
    except Exception as exc:
        logging.exception("PDF generation failed (mode=%s, output_dir=%s)", mode, output_dir)
        raise HTTPException(status_code=400, detail=f"PDF 생성 중 오류: {exc}")


def _open_path_in_explorer(target: Path) -> None:
    """
    Open target folder (or parent folder with file selected) reliably on Windows.
    Avoids `subprocess.Popen(["explorer.exe", f"/select,{target}"])` quoting bugs
    where paths containing spaces, commas, or Korean characters fall back to C:\\.
    """
    norm = os.path.normpath(str(target))
    if os.name == "nt":
        if target.is_file():
            try:
                ole32 = ctypes.windll.ole32
                shell32 = ctypes.windll.shell32
                ole32.CoInitialize(None)
                shell32.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
                shell32.ILCreateFromPathW.restype = ctypes.c_void_p
                shell32.SHOpenFolderAndSelectItems.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint,
                    ctypes.c_void_p,
                    ctypes.c_ulong,
                ]
                shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
                shell32.ILFree.argtypes = [ctypes.c_void_p]
                pidl = shell32.ILCreateFromPathW(norm)
                if pidl:
                    try:
                        hr = shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0)
                        if hr == 0:
                            return
                    finally:
                        shell32.ILFree(pidl)
            except Exception as exc:
                logging.warning("SHOpenFolderAndSelectItems failed for %s: %s", norm, exc)
            os.startfile(os.path.normpath(str(target.parent)))
            return
        os.startfile(norm)
        return
    subprocess.Popen(["explorer.exe", norm])


@app.post("/api/open-folder")
def api_open_folder(payload: dict[str, Any]) -> dict[str, Any]:
    raw = str(payload.get("path") or "").strip()
    if raw and Path(raw).is_absolute():
        cand = Path(raw)
        if cand.exists():
            target = cand
        elif cand.parent.is_dir():
            target = cand.parent
        else:
            target = resolve_output_dir(load_preferences()["output_dir"])
    else:
        target = resolve_output_dir(raw or load_preferences()["output_dir"])
    if target.is_file() or target.is_dir():
        _open_path_in_explorer(target)
    else:
        raise HTTPException(status_code=404, detail=f"폴더를 찾을 수 없습니다: {target}")
    return {"ok": True, "path": str(target)}


@app.post("/api/erp/launch")
def api_erp_launch(payload: dict[str, Any]) -> dict[str, Any]:
    site = str(payload.get("site") or "pms")
    navigate = bool(payload.get("navigate", False))
    use_auto_login = bool(payload.get("auto_login", True))
    try:
        if use_auto_login:
            creds = load_credentials()
            if creds and creds.get("user_id") and creds.get("password"):
                res = browser_mgr.auto_login_and_open_voucher(
                    site=site,
                    user_id=creds["user_id"],
                    password=creds["password"],
                    focus_ui_after=False,
                )
                return {"auto_login_used": True, **res}
        res = browser_mgr.launch_or_focus_erp(site, navigate_if_different=navigate)
        return {"ok": True, "auto_login_used": False, **res}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Edge ERP 창을 열지 못했습니다: {exc}")


@app.post("/api/erp/arrange")
def api_erp_arrange() -> dict[str, Any]:
    try:
        return browser_mgr.arrange_side_by_side()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"창 정렬 실패: {exc}")


@app.post("/api/erp/new-voucher")
def api_erp_new_voucher() -> dict[str, Any]:
    try:
        return browser_mgr.execute(lambda: prepare_new_voucher_in_context(browser_mgr.get_context_unlocked()))
    except Exception:
        return {"ok": True, "action": "erp_not_open", "message": "좌측 입력란을 초기화했습니다."}


@app.get("/api/erp/inspect")
def api_erp_inspect(save_dump: bool = False) -> dict[str, Any]:
    try:
        report = browser_mgr.execute(lambda: inspect_context(browser_mgr.get_context_unlocked()))
        dump_path = str(save_probe_report(report)) if save_dump else ""
        return {"ok": True, "dump_path": dump_path, **report}
    except Exception as exc:
        return JSONResponse(status_code=200, content={"ok": False, "error": str(exc)})


@app.post("/api/erp/fill")
def api_erp_fill(req: FillVoucherRequest) -> dict[str, Any]:
    try:
        result = browser_mgr.execute(lambda: fill_voucher_in_context(browser_mgr.get_context_unlocked(), req))
        if result.get("success") and req.project_code.strip():
            save_preferences(
                {
                    "employee_name": req.employee_name.strip() or None,
                    "project_code": req.project_code.strip(),
                    "project_name": req.project_name.strip(),
                }
            )
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/erp/prepare-approval")
async def api_erp_prepare_approval(
    draft_json: str = Form(...),
    output_dir: str = Form(""),
    existing_pdf_path: str = Form(""),
    keep_pdf_in_output_dir: bool = Form(False),
    files: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    """
    Step 2: Ensure PDF (merged bundle if evidence files attached, else settlement PDF) exists,
    then Save voucher -> verify slip_no -> open 결재상신 -> attach PDF -> STOP before final 결재 상신!
    By default (keep_pdf_in_output_dir=False), auto-generated attachment PDFs are created in %TEMP%
    and deleted immediately after upload so the user's output folder stays completely clean.
    """
    ephemeral_pdf: Path | None = None
    try:
        from core.pdf_service import build_output_paths, merge_pdfs, render_settlement_html

        draft = SettlementDraft.model_validate_json(draft_json)
        calc = calculate_settlement(draft)

        pdf_to_attach: Path | None = None
        pdf_saved_locally = False
        if existing_pdf_path.strip():
            cand = Path(existing_pdf_path.strip())
            if cand.is_file():
                pdf_to_attach = cand
                pdf_saved_locally = True

        generated_notice = ""
        if pdf_to_attach is None:
            from core.pdf_service import build_output_paths, merge_pdfs, render_settlement_html

            html = render_settlement_html(draft, calc)
            settlement_pdf = await asyncio.to_thread(browser_mgr.render_pdf_bytes, html)
            attachments: list[tuple[str, bytes]] = []
            for upload in files:
                if upload.filename:
                    attachments.append((upload.filename, await upload.read()))
            is_bundle = bool(attachments)
            pdf_bytes = await asyncio.to_thread(merge_pdfs, settlement_pdf, attachments) if is_bundle else settlement_pdf

            if keep_pdf_in_output_dir:
                prefs = load_preferences()
                target_dir, fallback_notice = resolve_output_dir_with_fallback(output_dir.strip() or prefs["output_dir"])
                try:
                    settlement_path, bundle_path = build_output_paths(draft, target_dir)
                    pdf_to_attach = bundle_path if is_bundle else settlement_path
                    pdf_to_attach.write_bytes(pdf_bytes)
                except OSError as write_exc:
                    logging.warning("Approval PDF write failed at %s: %s — retrying fallback", target_dir, write_exc)
                    fb_dir, _ = resolve_output_dir_with_fallback(str(Path.home() / "Downloads"))
                    settlement_path, bundle_path = build_output_paths(draft, fb_dir)
                    pdf_to_attach = bundle_path if is_bundle else settlement_path
                    pdf_to_attach.write_bytes(pdf_bytes)
                    fallback_notice = f"기본 폴더 쓰기 실패로 {fb_dir}에 저장했습니다."
                generated_notice = fallback_notice
                pdf_saved_locally = True
            else:
                TEMP_AUTO_PDF_DIR.mkdir(parents=True, exist_ok=True)
                settlement_path, bundle_path = build_output_paths(draft, TEMP_AUTO_PDF_DIR)
                pdf_to_attach = bundle_path if is_bundle else settlement_path
                pdf_to_attach.write_bytes(pdf_bytes)
                ephemeral_pdf = pdf_to_attach
                pdf_saved_locally = False

        result = await asyncio.to_thread(
            browser_mgr.execute,
            lambda: save_and_prepare_approval(browser_mgr.get_context_unlocked(), pdf_to_attach),
        )
        if result.get("success"):
            save_preferences(
                {
                    "erp_site": draft.erp_site,
                    "employee_name": draft.employee_name or None,
                    "employee_type": draft.employee_type,
                    "department_name": draft.department_name or None,
                    "account_class_mode": draft.account_class_mode,
                    "fuel_type": draft.fuel_type,
                    "fuel_unit_price": draft.fuel_unit_price,
                    "project_code": draft.project_code,
                    "project_name": draft.project_name,
                    "output_dir": output_dir or None,
                }
            )
        result["fallback_notice"] = generated_notice
        result["pdf_saved_locally"] = pdf_saved_locally
        if not pdf_saved_locally:
            result["pdf_path"] = ""
        return result
    except Exception as exc:
        logging.exception("Prepare approval workflow failed")
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        if ephemeral_pdf is not None:
            try:
                ephemeral_pdf.unlink(missing_ok=True)
            except Exception:
                pass
