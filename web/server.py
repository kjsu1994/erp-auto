from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import subprocess
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.calculator import calculate_settlement
from core.credentials import (
    delete_credentials,
    get_credential_status,
    load_credentials,
    save_credentials,
)
from core.excel_importer import import_excel_bytes
from core.models import FillVoucherRequest, SettlementDraft
from core.paths import get_resource_root
from core.pdf_service import (
    build_output_paths,
    html_to_pdf_bytes,
    merge_pdfs,
    render_settlement_html,
)
from core.preferences import (
    load_preferences,
    remove_recent_project,
    resolve_output_dir,
    resolve_output_dir_with_fallback,
    save_preferences,
)
from erp.approval_workflow import save_and_prepare_approval
from erp.browser_manager import ErpBrowserManager
from erp.voucher_filler import fill_voucher_in_context, inspect_context, save_probe_report

STATIC_DIR = get_resource_root() / "web" / "static"

browser_mgr = ErpBrowserManager()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    browser_mgr.close()


app = FastAPI(title="IMT 출장·외근 정산 및 ERP 자동화", lifespan=lifespan)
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
        "preferences": load_preferences(),
        "browser": browser_mgr.status(),
        "credentials": get_credential_status(),
    }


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
    calc = calculate_settlement(draft)
    return render_settlement_html(draft, calc)


@app.post("/api/pdf/preview-window")
def api_pdf_preview_window(draft: SettlementDraft) -> dict[str, Any]:
    calc = calculate_settlement(draft)
    html = render_settlement_html(draft, calc)
    opened = browser_mgr.open_native_preview(html)
    return {"ok": opened}


@app.post("/api/pdf/generate")
async def api_pdf_generate(
    draft_json: str = Form(...),
    mode: str = Form("settlement"),
    output_dir: str = Form(""),
    files: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    try:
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
        settlement_pdf = browser_mgr.render_pdf_bytes(html)
        try:
            settlement_path, bundle_path = build_output_paths(draft, target_dir)
            settlement_path.write_bytes(settlement_pdf)
        except OSError as write_exc:
            logging.warning("Primary PDF write failed at %s: %s — retrying fallback dir", target_dir, write_exc)
            fb_dir, _ = resolve_output_dir_with_fallback(str(Path.home() / "Downloads"))
            settlement_path, bundle_path = build_output_paths(draft, fb_dir)
            settlement_path.write_bytes(settlement_pdf)
            fallback_notice = f"기본 폴더({target_dir}) 쓰기 실패로 {fb_dir}에 저장했습니다."

        result_path = settlement_path
        attached_count = 0
        if mode == "bundle":
            attachments: list[tuple[str, bytes]] = []
            for upload in files:
                if upload.filename:
                    attachments.append((upload.filename, await upload.read()))
            merged = merge_pdfs(settlement_pdf, attachments)
            bundle_path.write_bytes(merged)
            result_path = bundle_path
            attached_count = len(attachments)

        return {
            "ok": True,
            "mode": mode,
            "settlement_path": str(settlement_path),
            "bundle_path": str(bundle_path) if mode == "bundle" else "",
            "primary_path": str(result_path),
            "output_dir": str(settlement_path.parent),
            "fallback_notice": fallback_notice,
            "attached_count": attached_count,
            "total_amount": calc.total_amount,
        }
    except Exception as exc:
        logging.exception("PDF generation failed (mode=%s, output_dir=%s)", mode, output_dir)
        raise HTTPException(status_code=400, detail=f"PDF 생성 중 오류: {exc}")


@app.post("/api/open-folder")
def api_open_folder(payload: dict[str, Any]) -> dict[str, Any]:
    raw = str(payload.get("path") or "").strip()
    target = Path(raw) if (raw and Path(raw).is_absolute() and Path(raw).exists()) else resolve_output_dir(raw or load_preferences()["output_dir"])
    if target.is_file():
        subprocess.Popen(["explorer.exe", f"/select,{target}"])
    elif target.is_dir():
        subprocess.Popen(["explorer.exe", str(target)])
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
    files: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    """
    Step 2: Ensure PDF (merged bundle if evidence files attached, else settlement PDF) exists,
    then Save voucher -> verify slip_no -> open 결재상신 -> attach PDF -> STOP before final 결재 상신!
    """
    try:
        draft = SettlementDraft.model_validate_json(draft_json)
        calc = calculate_settlement(draft)

        pdf_to_attach: Path | None = None
        if existing_pdf_path.strip():
            cand = Path(existing_pdf_path.strip())
            if cand.is_file():
                pdf_to_attach = cand

        generated_notice = ""
        if pdf_to_attach is None:
            prefs = load_preferences()
            target_dir, fallback_notice = resolve_output_dir_with_fallback(output_dir.strip() or prefs["output_dir"])
            html = render_settlement_html(draft, calc)
            settlement_pdf = browser_mgr.render_pdf_bytes(html)
            try:
                settlement_path, bundle_path = build_output_paths(draft, target_dir)
                settlement_path.write_bytes(settlement_pdf)
            except OSError as write_exc:
                logging.warning("Approval PDF write failed at %s: %s — retrying fallback", target_dir, write_exc)
                fb_dir, _ = resolve_output_dir_with_fallback(str(Path.home() / "Downloads"))
                settlement_path, bundle_path = build_output_paths(draft, fb_dir)
                settlement_path.write_bytes(settlement_pdf)
                fallback_notice = f"기본 폴더 쓰기 실패로 {fb_dir}에 저장했습니다."

            attachments: list[tuple[str, bytes]] = []
            for upload in files:
                if upload.filename:
                    attachments.append((upload.filename, await upload.read()))
            if attachments:
                merged = merge_pdfs(settlement_pdf, attachments)
                bundle_path.write_bytes(merged)
                pdf_to_attach = bundle_path
            else:
                pdf_to_attach = settlement_path
            generated_notice = fallback_notice

        result = browser_mgr.execute(
            lambda: save_and_prepare_approval(browser_mgr.get_context_unlocked(), pdf_to_attach)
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
        return result
    except Exception as exc:
        logging.exception("Prepare approval workflow failed")
        raise HTTPException(status_code=400, detail=str(exc))
