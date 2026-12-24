from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path
from typing import Any

from erp.voucher_filler import _ensure_bridge, _find_voucher_targets, _is_local_ui_page


def _parse_amount(text: str) -> float:
    cleaned = "".join(ch for ch in str(text or "") if ch.isdigit() or ch in ".-")
    try:
        return float(cleaned) if cleaned else 0.0
    except ValueError:
        return 0.0


def _find_visible_approval_frame(context):
    """
    Locate the opened SystemEver LiteGW approval screen (/Home/ErpEApproval/... or mock #approvalFrame).
    Returns (page, frame) or None.
    """
    for page in context.pages:
        if _is_local_ui_page(page):
            continue
        for frame in page.frames:
            url = (frame.url or "").lower()
            try:
                is_appr_url = "/home/erpeapproval/" in url or "erpeapproval" in url
                if frame.parent_frame is not None:
                    el = frame.frame_element()
                    box = el.bounding_box()
                    if not box or box["width"] < 200 or box["height"] < 200:
                        continue
                    el_id = (el.get_attribute("id") or "").lower()
                    if is_appr_url or "approval" in el_id:
                        if frame.locator("input[type='file'], #btnLiteGWSave").count() > 0:
                            return page, frame
                elif is_appr_url:
                    if frame.locator("input[type='file'], #btnLiteGWSave").count() > 0:
                        return page, frame
            except Exception:
                continue
    return None


def _click_toolbar_button(voucher_frame, button_type: int, label: str) -> bool:
    """
    Click a SystemEver #tlbPage_tbl toolbar button using real Playwright click().
    Handles both wide layout (direct visible button) and narrow layout (#btnPgmToolbarMore dropdown).
    """
    direct = voucher_frame.locator(f"#tlbPage_tbl li[type='{button_type}'] a:visible").first
    try:
        if direct.count() > 0:
            parent_cls = voucher_frame.evaluate(
                "(t) => document.querySelector(`#tlbPage_tbl li[type='${t}']`)?.className || ''",
                str(button_type),
            )
            if "Dis" in parent_cls.split():
                return False
            direct.click(timeout=5000)
            return True
    except Exception:
        pass

    # Fallback: narrow window collapses toolbar buttons into #btnPgmToolbarMore ("모든기능")
    try:
        more_btn = voucher_frame.locator("#btnPgmToolbarMore:visible").first
        if more_btn.count() > 0:
            more_btn.click(timeout=3000)
            time.sleep(0.35)
            item = voucher_frame.locator(
                f"a.item:has-text('{label}'):visible, li:has-text('{label}') a:visible"
            ).first
            if item.count() > 0:
                item.click(timeout=5000)
                return True
    except Exception:
        pass

    # Secondary fallback by exact text inside toolbar
    try:
        by_text = voucher_frame.locator(f"#tlbPage_tbl li:has-text('{label}') a:visible").first
        if by_text.count() > 0:
            by_text.click(timeout=5000)
            return True
    except Exception:
        pass
    return False


def _poll_and_handle_system_dialog(page) -> tuple[bool, str, bool]:
    """
    Check for a visible SystemEver alert/confirm dialog on the top-level page.
    Returns (found, message_text, is_error).
    """
    try:
        info = page.evaluate("""() => {
            const popup = document.querySelector('#messagePopup');
            const errBox = document.querySelector('#btnCloseSheetErrMessageArea');
            if (errBox && errBox.getBoundingClientRect().width > 0) {
                const wrap = errBox.closest('div, section') || document.body;
                return {found: true, isError: true, text: (wrap.innerText || '').replace(/\\s+/g,' ').trim().slice(0, 300)};
            }
            if (popup && popup.getBoundingClientRect().width > 0 && getComputedStyle(popup).display !== 'none') {
                const content = popup.querySelector('.msgContent, .msgBox');
                const cls = String(content?.className || popup.className || '');
                const txt = (content?.innerText || popup.innerText || '').replace(/\\s+/g,' ').trim().slice(0, 300);
                const isErr = /error|err|warn/i.test(cls) || /(오류|실패|입력하세요|필수|일치하지|없습니다|불가)/.test(txt);
                const isOk = /(저장되었습니다|완료되었습니다|처리되었습니다)/.test(txt);
                return {found: true, isError: isErr && !isOk, text: txt};
            }
            return {found: false, isError: false, text: ''};
        }""")
    except Exception:
        return False, "", False

    if not info or not info.get("found"):
        return False, "", False

    # Acknowledge/dismiss dialog cleanly
    for sel in ("#msgBtnOk:visible", "#msgBtnOkAsync:visible", "#btnCloseSheetErrMessageArea:visible"):
        try:
            btn = page.locator(sel).first
            if btn.count() > 0:
                btn.click(timeout=2000)
                time.sleep(0.35)
                break
        except Exception:
            continue

    return True, str(info.get("text") or ""), bool(info.get("isError"))


def _stage_local_copy_for_browser_upload(pdf_path: Path) -> Path:
    r"""
    Write a fresh pure-byte copy of the PDF into local %TEMP%\imt_erp_upload_stage\<exact_name>.
    Using read_bytes() -> write_bytes() (instead of shutil.copy2) strips any corporate virtual
    security-disk (O:\) metadata / alternate data streams that cause Edge's XHR upload
    (POST /File/UploadFileData) to abort with status=0 ('서버 응답을 받지 못했습니다').
    """
    stage_dir = Path(tempfile.gettempdir()) / "imt_erp_upload_stage"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged = stage_dir / pdf_path.name
    try:
        raw = pdf_path.read_bytes()
        staged.write_bytes(raw)
        return staged
    except Exception as exc:
        logging.warning("Failed to stage local pure-byte copy (%s -> %s): %s", pdf_path, staged, exc)
        return pdf_path


def _wait_approval_ready(page, appr_frame, timeout_sec: float = 15.0) -> None:
    """
    Wait until SystemEver /Home/ErpEApproval/ finishes loading:
      1) #divOpenPageLoading overlay is hidden
      2) #btnLiteGWSave is visible
      3) div.fileUpload <input type="file"> exists, kuiFileUpload jQuery 'change' handler is bound,
         and parent control AttachFileConstSeq > 0
      4) Brief settle delay so initial LoadFile() -> fnClearItems() completes before attaching
    """
    deadline = time.time() + timeout_sec
    is_live_systemever = "/home/erpeapproval/" in (appr_frame.url or "").lower()
    while time.time() < deadline:
        try:
            loading_vis = page.evaluate("""() => {
                const el = document.querySelector('#divOpenPageLoading');
                if (!el) return false;
                const st = getComputedStyle(el);
                return st.display !== 'none' && st.visibility !== 'hidden' && el.getBoundingClientRect().width > 0;
            }""")
            ready = appr_frame.evaluate(
                """(isLive) => {
                    const inp = document.querySelector("div.fileUpload input[type='file'], div.upload input[type='file'], input[type='file'][id$='_file'], input[type='file']");
                    const saveBtn = document.querySelector("#btnLiteGWSave");
                    if (!inp || !saveBtn) return false;
                    if (saveBtn.getBoundingClientRect().width <= 0) return false;
                    if (isLive) {
                        if (!window.$ || !window.$._data) return false;
                        const ev = window.$._data(inp, 'events');
                        if (!ev || !ev.change || ev.change.length === 0) return false;
                        const ctrl = window.$(inp).parent()[0];
                        if (!ctrl || Number(ctrl.AttachFileConstSeq || 0) <= 0) return false;
                    }
                    return true;
                }""",
                is_live_systemever,
            )
            if not loading_vis and ready:
                break
        except Exception:
            pass
        time.sleep(0.35)
    time.sleep(2.5 if is_live_systemever else 0.3)


def _attach_pdf_to_approval_frame(page, appr_frame, pdf_path: Path) -> tuple[bool, str]:
    r"""
    Attach a single PDF file inside the SystemEver /Home/ErpEApproval/ iframe.
    Stages a pure-byte local copy in %TEMP% first (prevents O:\ security-disk XHR blocks),
    waits for kuiFileUpload AttachFileConstSeq & jQuery change readiness, and verifies
    confirmed server upload (li[data-uploadidx] / KB / 파일삭제) + zero error popups.
    NEVER clicks #btnLiteGWSave (final approval submit).
    """
    filename = pdf_path.name
    stem_check = filename.lower()
    is_live_systemever = "/home/erpeapproval/" in (appr_frame.url or "").lower()

    def _is_file_listed() -> bool:
        try:
            info = appr_frame.evaluate(
                """(isLive) => {
                    const ul = document.querySelector('div.fileUpload ul.uploadFileList, ul.uploadFileList, ul[id$="_ul"], .fileList, #fileList');
                    if (!ul) return {text: '', confirmed: false};
                    const text = ul.innerText || ul.textContent || '';
                    const hasUploadIdx = ul.querySelectorAll('li[data-uploadidx]').length > 0;
                    return {text, confirmed: isLive ? hasUploadIdx : true};
                }""",
                is_live_systemever,
            )
            low = str((info or {}).get("text") or "").lower()
            if stem_check not in low:
                return False
            if is_live_systemever:
                return bool(info.get("confirmed")) or any(tok in low for tok in ("kb", "mb", "파일삭제", "미리보기"))
            return True
        except Exception:
            return False

    def _check_upload_error() -> str:
        found, dlg_text, is_err = _poll_and_handle_system_dialog(page)
        if found and is_err:
            return dlg_text
        try:
            err_txt = appr_frame.evaluate("""() => {
                for (const el of document.querySelectorAll('.msgWrap, [class*="fail" i], [class*="error" i]')) {
                    const st = getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden') continue;
                    const r = el.getBoundingClientRect();
                    const t = (el.innerText || '').replace(/\\s+/g,' ').trim();
                    if (r.width > 30 && r.height > 20 && /(실패|오류|응답을 받지 못했습니다)/.test(t)) {
                        return t.slice(0, 220);
                    }
                }
                return '';
            }""")
            if err_txt:
                return str(err_txt)
        except Exception:
            pass
        return ""

    _wait_approval_ready(page, appr_frame)

    if _is_file_listed():
        return True, f"이미 첨부됨 ({filename})"

    upload_file = _stage_local_copy_for_browser_upload(pdf_path)

    # Strategy 1: Native set_input_files scoped to div.fileUpload <input type="file">
    file_input = appr_frame.locator(
        "div.fileUpload input[type='file'], div.upload input[type='file'], input[type='file'][id$='_file']"
    ).first
    if file_input.count() > 0:
        for attempt in range(2):
            try:
                if attempt > 0:
                    appr_frame.evaluate(
                        """() => {
                            const inp = document.querySelector("div.fileUpload input[type='file'], div.upload input[type='file'], input[type='file'][id$='_file']");
                            if (inp) inp.value = '';
                        }"""
                    )
                    time.sleep(1.5)
                file_input.set_input_files(str(upload_file))
                deadline = time.time() + 10.0
                while time.time() < deadline:
                    err_msg = _check_upload_error()
                    if err_msg:
                        return False, f"파일 업로드 오류: {err_msg}"
                    if _is_file_listed():
                        time.sleep(1.0)
                        err_after = _check_upload_error()
                        if err_after:
                            return False, f"파일 업로드 오류: {err_after}"
                        if _is_file_listed():
                            return True, f"PDF 자동 첨부 완료 ({filename})"
                    time.sleep(0.4)
            except Exception as exc:
                logging.warning("set_input_files attempt %d failed on approval iframe: %s", attempt + 1, exc)

    # Strategy 2: Click ONLY inside div.fileUpload (never btnAddDeleteLinkedDoc!) with expect_file_chooser
    trigger = appr_frame.locator(
        "div.fileUpload a.btnAddFile:visible, div.fileUpload a[id$='_add']:visible, div.fileUpload div.uploadNoFile:visible"
    ).first
    if trigger.count() > 0:
        try:
            with page.expect_file_chooser(timeout=5000) as fc_info:
                trigger.click()
            fc_info.value.set_files(str(upload_file))
            deadline = time.time() + 10.0
            while time.time() < deadline:
                err_msg = _check_upload_error()
                if err_msg:
                    return False, f"파일 업로드 오류: {err_msg}"
                if _is_file_listed():
                    time.sleep(1.0)
                    err_after = _check_upload_error()
                    if err_after:
                        return False, f"파일 업로드 오류: {err_after}"
                    if _is_file_listed():
                        return True, f"PDF 자동 첨부 완료 ({filename})"
                time.sleep(0.4)
        except Exception as exc:
            logging.warning("expect_file_chooser fallback failed: %s", exc)

    return False, f"전자결재 파일 첨부 영역에 '{filename}' 반영을 확인하지 못했습니다. 오른쪽 화면에서 직접 첨부해 주세요."


def save_and_prepare_approval(context, pdf_path: str | Path) -> dict[str, Any]:
    """
    Safe Step 2 workflow:
      1) Pre-save safety checks (balanced debit/credit, non-zero total)
      2) Resume-aware:
         - If /Home/ErpEApproval/ is already open -> jump straight to PDF attachment
         - If #txtSlipMstID_txt already has a slip_no -> skip Save (avoid duplicates) and click 결재상신
         - Otherwise click 저장 -> verify #txtSlipMstID_txt -> click 결재상신
      3) Wait for /Home/ErpEApproval/ iframe and attach the PDF file automatically
      4) STOP right before final #btnLiteGWSave ('결재 상신') button!

    INVARIANT: final_approval_submitted is ALWAYS False. Never clicks #btnLiteGWSave.
    """
    pdf_file = Path(pdf_path).resolve()
    if not pdf_file.exists() or not pdf_file.is_file():
        raise FileNotFoundError(f"첨부할 PDF 파일을 찾을 수 없습니다: {pdf_file}")

    steps: list[dict[str, Any]] = []
    slip_no = ""

    # Check if approval screen is already open (Resume-Safe!)
    appr_hit = _find_visible_approval_frame(context)
    if appr_hit is not None:
        appr_page, appr_frame = appr_hit
        try:
            appr_page.bring_to_front()
        except Exception:
            pass
        steps.append({"step": "전표 저장 및 결재상신 화면", "ok": True, "detail": "이미 열려 있는 전자결재 화면을 감지했습니다."})
        attached_ok, attach_detail = _attach_pdf_to_approval_frame(appr_page, appr_frame, pdf_file)
        steps.append({"step": "통합 증빙 PDF 자동 첨부", "ok": attached_ok, "detail": attach_detail})
        return {
            "success": attached_ok,
            "steps": steps,
            "slip_no": slip_no,
            "pdf_path": str(pdf_file),
            "attached_file": pdf_file.name if attached_ok else "",
            "final_approval_submitted": False,
            "note": (
                "PDF 첨부 완료! 오른쪽 전자결재 화면에서 [수신(팀장)]과 첨부파일을 확인한 뒤 파란색 [결재 상신] 버튼만 직접 클릭하세요."
                if attached_ok
                else attach_detail
            ),
        }

    # Find voucher iframe
    main_target, _ = _find_voucher_targets(context)
    if main_target is None:
        raise RuntimeError(
            "현재 열린 Edge 화면에서 SystemEver '전표입력' 화면을 찾지 못했습니다. "
            "먼저 1단계 전표 입력을 완료해 주세요."
        )

    page, voucher_frame, _main_meta = main_target
    _ensure_bridge(voucher_frame)
    try:
        page.bring_to_front()
    except Exception:
        pass

    summary = voucher_frame.evaluate("() => window.__IMT_SPREAD__.readVoucherSummary()")
    slip_no = str(summary.get("slipNo") or "").strip()
    dr_amt = _parse_amount(summary.get("drAmt", "0"))
    cr_amt = _parse_amount(summary.get("crAmt", "0"))
    balance = _parse_amount(summary.get("balance", "0"))

    # Step 1: Save voucher (only if not already saved)
    if slip_no:
        steps.append({"step": "전표 저장", "ok": True, "detail": f"이미 저장된 전표번호 확인 ({slip_no}) — 중복 저장 건너뜀"})
    else:
        # Pre-save safety gate: must be non-zero and balanced!
        if dr_amt <= 0 or cr_amt <= 0 or abs(balance) > 0.01 or abs(dr_amt - cr_amt) > 0.01:
            msg = (
                f"저장 전 안전 검증 실패: 차변({summary.get('drAmt') or '0'})과 대변({summary.get('crAmt') or '0'})이 "
                f"일치하지 않거나 0원입니다(차액: {summary.get('balance') or '0'}). 먼저 1단계 전표 입력을 확인하세요."
            )
            steps.append({"step": "저장 전 안전 검증", "ok": False, "detail": msg})
            return {
                "success": False,
                "steps": steps,
                "slip_no": "",
                "pdf_path": str(pdf_file),
                "attached_file": "",
                "final_approval_submitted": False,
                "note": msg,
            }

        if not _click_toolbar_button(voucher_frame, 13, "저장"):
            msg = "상단 툴바에서 '저장' 버튼을 찾지 못했습니다."
            steps.append({"step": "전표 저장", "ok": False, "detail": msg})
            return {
                "success": False,
                "steps": steps,
                "slip_no": "",
                "pdf_path": str(pdf_file),
                "attached_file": "",
                "final_approval_submitted": False,
                "note": msg,
            }

        save_deadline = time.time() + 12.0
        save_error = ""
        while time.time() < save_deadline:
            time.sleep(0.45)
            found_dlg, dlg_text, is_err = _poll_and_handle_system_dialog(page)
            if found_dlg and is_err:
                save_error = dlg_text or "ERP 전표 저장 중 오류가 발생했습니다."
                break
            cur_summary = voucher_frame.evaluate("() => window.__IMT_SPREAD__.readVoucherSummary()")
            slip_no = str(cur_summary.get("slipNo") or "").strip()
            if slip_no:
                # Dismiss trailing success dialog if still visible
                _poll_and_handle_system_dialog(page)
                break

        if save_error or not slip_no:
            msg = save_error or "저장 후 전표번호(#txtSlipMstID_txt)가 생성되지 않았습니다. 오른쪽 ERP 화면을 확인해 주세요."
            steps.append({"step": "전표 저장", "ok": False, "detail": msg})
            return {
                "success": False,
                "steps": steps,
                "slip_no": "",
                "pdf_path": str(pdf_file),
                "attached_file": "",
                "final_approval_submitted": False,
                "note": msg,
            }
        steps.append({"step": "전표 저장", "ok": True, "detail": f"저장 완료 (전표번호: {slip_no})"})

    # Step 2: Click '결재상신' toolbar button (type=115) to open approval modal
    time.sleep(0.4)
    if not _click_toolbar_button(voucher_frame, 115, "결재상신"):
        msg = f"전표({slip_no})는 저장되었으나 상단 '결재상신' 버튼을 찾지 못했습니다."
        steps.append({"step": "결재상신 화면 진입", "ok": False, "detail": msg})
        return {
            "success": False,
            "steps": steps,
            "slip_no": slip_no,
            "pdf_path": str(pdf_file),
            "attached_file": "",
            "final_approval_submitted": False,
            "note": msg,
        }

    appr_deadline = time.time() + 14.0
    appr_hit = None
    appr_error = ""
    while time.time() < appr_deadline:
        time.sleep(0.5)
        found_dlg, dlg_text, is_err = _poll_and_handle_system_dialog(page)
        if found_dlg and is_err:
            appr_error = dlg_text
            break
        appr_hit = _find_visible_approval_frame(context)
        if appr_hit is not None:
            break

    if appr_error or appr_hit is None:
        msg = appr_error or f"전표({slip_no}) 저장 후 전자결재 화면 로딩을 확인하지 못했습니다."
        steps.append({"step": "결재상신 화면 진입", "ok": False, "detail": msg})
        return {
            "success": False,
            "steps": steps,
            "slip_no": slip_no,
            "pdf_path": str(pdf_file),
            "attached_file": "",
            "final_approval_submitted": False,
            "note": msg,
        }
    steps.append({"step": "결재상신 화면 진입", "ok": True, "detail": "전자결재 작성 화면 연결 완료"})

    # Step 3: Attach PDF automatically inside /Home/ErpEApproval/ iframe (STOP before #btnLiteGWSave!)
    time.sleep(0.6)
    appr_page, appr_frame = appr_hit
    attached_ok, attach_detail = _attach_pdf_to_approval_frame(appr_page, appr_frame, pdf_file)
    steps.append({"step": "통합 증빙 PDF 자동 첨부", "ok": attached_ok, "detail": attach_detail})

    return {
        "success": attached_ok,
        "steps": steps,
        "slip_no": slip_no,
        "pdf_path": str(pdf_file),
        "attached_file": pdf_file.name if attached_ok else "",
        "final_approval_submitted": False,
        "note": (
            f"결재 준비 완료 (전표번호: {slip_no})! 오른쪽 화면에서 [수신(팀장)]과 첨부파일({pdf_file.name})을 확인한 뒤 파란색 [결재 상신] 버튼만 직접 클릭하세요."
            if attached_ok
            else attach_detail
        ),
    }


def delete_current_voucher_for_cleanup(context) -> tuple[bool, str]:
    """
    Utility used ONLY by live test teardown to close #devDlgArea and delete a newly created test voucher
    so production ERP retains zero test artifacts.
    """
    for page in context.pages:
        if _is_local_ui_page(page):
            continue
        try:
            _poll_and_handle_system_dialog(page)
            # Close #devDlgArea modal if open (real SystemEver uses a.devDlgPgmClose / a.Close)
            close_btn = page.locator(
                "#devDlgArea a.devDlgPgmClose:visible, #devDlgArea a.Close:visible, #devDlgArea .btnClose:visible, #devDlgArea button[title='닫기']:visible"
            ).first
            if close_btn.count() > 0:
                close_btn.click(timeout=2000)
                time.sleep(0.5)
            else:
                page.evaluate("() => { const d = document.querySelector('#devDlgArea'); if (d) d.style.display = 'none'; }")
                time.sleep(0.4)
            _poll_and_handle_system_dialog(page)
        except Exception:
            pass

    main_target, _ = _find_voucher_targets(context)
    if main_target is None:
        return False, "voucher frame not found"
    page, voucher_frame, _ = main_target
    _ensure_bridge(voucher_frame)

    if not _click_toolbar_button(voucher_frame, 15, "삭제"):
        return False, "delete button not clickable"

    deadline = time.time() + 10.0
    while time.time() < deadline:
        time.sleep(0.45)
        _poll_and_handle_system_dialog(page)
        summary = voucher_frame.evaluate("() => window.__IMT_SPREAD__.readVoucherSummary()")
        if not str(summary.get("slipNo") or "").strip():
            return True, "deleted"
    return False, "slip_no remained after delete"
