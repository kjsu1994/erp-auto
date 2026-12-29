from __future__ import annotations

import ctypes
import json
import math
import time
from pathlib import Path
from typing import Any

from core.models import FillVoucherRequest, VoucherLine
from core.paths import get_resource_root
from core.preferences import get_app_data_dir

BRIDGE_JS = (get_resource_root() / "erp" / "spread_bridge.js").read_text(encoding="utf-8")


def _normalize(val: str) -> str:
    return "".join(ch for ch in str(val or "").lower() if ch.isalnum() or "\uac00" <= ch <= "\ud7a3")


def _set_windows_clipboard(text: str) -> bool:
    """Write UTF-16LE text directly to the Windows clipboard via Win32 CF_UNICODETEXT."""
    try:
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p

        data = (text + "\x00").encode("utf-16-le")
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not h_mem:
                return False
            ptr = kernel32.GlobalLock(h_mem)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(h_mem)
            return bool(user32.SetClipboardData(CF_UNICODETEXT, h_mem))
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def _ensure_bridge(frame) -> bool:
    try:
        installed = frame.evaluate("() => Boolean(window.__IMT_SPREAD__)")
        if not installed:
            frame.evaluate(BRIDGE_JS)
        return True
    except Exception:
        return False


def _frame_offset(frame) -> tuple[float, float]:
    """Compute cumulative (x, y) offset of an iframe relative to its top-level page viewport."""
    ox, oy = 0.0, 0.0
    cur = frame
    while cur.parent_frame is not None:
        try:
            el = cur.frame_element()
            box = el.bounding_box()
            if box:
                ox += float(box["x"])
                oy += float(box["y"])
        except Exception:
            break
        cur = cur.parent_frame
    return ox, oy


def _cell_page_coords(frame, grid_index: int, row: int, col: int) -> tuple[float, float] | None:
    rect = frame.evaluate(
        "([idx, r, c]) => window.__IMT_SPREAD__.getCellRectInFrame(idx, r, c)",
        [grid_index, row, col],
    )
    if not rect:
        return None
    ox, oy = _frame_offset(frame)
    try:
        x = ox + float(rect["centerX"])
        y = oy + float(rect["centerY"])
    except (TypeError, ValueError, KeyError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


def _row_header_page_coords(frame, grid_index: int, row: int) -> tuple[float, float] | None:
    rect = frame.evaluate(
        "([idx, r]) => window.__IMT_SPREAD__.getRowHeaderRectInFrame(idx, r)",
        [grid_index, row],
    )
    if not rect:
        return None
    ox, oy = _frame_offset(frame)
    try:
        x = ox + float(rect["centerX"])
        y = oy + float(rect["centerY"])
    except (TypeError, ValueError, KeyError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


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


def _confirm_row_delete_dialog(page, timeout_sec: float = 3.0) -> bool:
    """Wait for SystemEver's '#messagePopup' row-delete confirmation dialog and click '#msgBtnOk'."""
    deadline = time.time() + timeout_sec
    clicked = False
    while time.time() < deadline:
        try:
            ok_btn = page.locator("#messagePopup:visible #msgBtnOk:visible").first
            if ok_btn.count() > 0:
                ok_btn.click(timeout=2000)
                clicked = True
                break
        except Exception:
            pass
        time.sleep(0.12)

    if not clicked:
        return False

    close_deadline = time.time() + 1.5
    while time.time() < close_deadline:
        try:
            if page.locator("#messagePopup:visible").count() == 0:
                break
        except Exception:
            break
        time.sleep(0.1)
    return True


def _clear_existing_unsaved_rows(context, page, main_frame, main_meta: dict[str, Any]) -> dict[str, Any]:
    """
    Cleanly remove existing unsaved rows in #SS_Row_c via real mouse row-header selection
    (click firstRow -> Shift+click lastRow) + toolbar '행삭제'(type=16) + '#msgBtnOk' confirm.
    """
    _dismiss_open_code_help_modals(context)
    initial = main_frame.evaluate(
        "(idx) => window.__IMT_SPREAD__.findFilledRowRange(idx, 100)",
        main_meta["index"],
    ) or {"count": 0, "firstRow": -1, "lastRow": -1, "rows": []}
    initial_count = int(initial.get("count") or 0)
    if initial_count <= 0:
        return {"ok": True, "deleted": 0, "remaining": 0, "note": ""}

    remaining_info = initial
    for _attempt in range(3):
        first_row = int(remaining_info.get("firstRow", -1))
        last_row = int(remaining_info.get("lastRow", -1))
        if first_row < 0 or last_row < first_row:
            break

        first_coords = _row_header_page_coords(main_frame, main_meta["index"], first_row)
        if not first_coords:
            break
        page.mouse.click(first_coords[0], first_coords[1])
        time.sleep(0.15)

        if last_row > first_row:
            last_coords = _row_header_page_coords(main_frame, main_meta["index"], last_row)
            if not last_coords:
                break
            page.keyboard.down("Shift")
            try:
                time.sleep(0.05)
                page.mouse.click(last_coords[0], last_coords[1])
                time.sleep(0.05)
            finally:
                page.keyboard.up("Shift")
            time.sleep(0.2)

        if not _click_toolbar_button(main_frame, 16, "행삭제"):
            break

        _confirm_row_delete_dialog(page, timeout_sec=3.0)
        time.sleep(0.35)
        _dismiss_open_code_help_modals(context)

        remaining_info = main_frame.evaluate(
            "(idx) => window.__IMT_SPREAD__.findFilledRowRange(idx, 100)",
            main_meta["index"],
        ) or {"count": 0, "firstRow": -1, "lastRow": -1, "rows": []}
        if int(remaining_info.get("count") or 0) == 0:
            return {
                "ok": True,
                "deleted": initial_count,
                "remaining": 0,
                "note": f"기존 {initial_count}행 삭제 후 1행부터 새로 입력",
            }

    remaining_count = int(remaining_info.get("count") or 0)
    return {
        "ok": remaining_count == 0,
        "deleted": max(initial_count - remaining_count, 0),
        "remaining": remaining_count,
        "note": (
            f"기존 {initial_count}행 삭제 후 1행부터 새로 입력"
            if remaining_count == 0
            else f"기존 미저장 행({remaining_count}행 남음)을 자동으로 비우지 못했습니다. 오른쪽 ERP에서 행삭제 후 다시 시도해 주세요."
        ),
    }


def _is_local_ui_page(page) -> bool:
    try:
        low = (page.url or "").lower()
        return low.startswith("http://127.0.0.1:") or low.startswith("http://localhost:")
    except Exception:
        return False


def inspect_context(context) -> dict[str, Any]:
    """Inspect all open ERP pages and all frames (including cross-origin iframes) in read-only mode."""
    pages_report: list[dict[str, Any]] = []
    main_hit = None
    mgmt_hit = None
    identity = {"departmentName": "", "employeeName": ""}
    site = "pms"

    for p_idx, page in enumerate(context.pages):
        if _is_local_ui_page(page):
            continue
        try:
            url = page.url
            title = page.title()
        except Exception:
            continue
        if "mfg.systemevererp.com" in url.lower():
            site = "mfg"
        elif "pms.systemevererp.com" in url.lower():
            site = "pms"

        frames_report = []
        for f_idx, frame in enumerate(page.frames):
            f_url = ""
            try:
                f_url = frame.url
            except Exception:
                pass
            if not _ensure_bridge(frame):
                frames_report.append({"frame_index": f_idx, "url": f_url, "bridge": False})
                continue

            try:
                instances = frame.evaluate("() => window.__IMT_SPREAD__.describeInstances()")
                ident = frame.evaluate("() => window.__IMT_SPREAD__.readIdentity()")
                date_info = frame.evaluate("() => window.__IMT_SPREAD__.findAccountingDateRect()")
            except Exception as exc:
                frames_report.append({"frame_index": f_idx, "url": f_url, "error": str(exc)})
                continue

            if ident.get("employeeName") and not identity["employeeName"]:
                identity["employeeName"] = ident["employeeName"]
            if ident.get("departmentName") and not identity["departmentName"]:
                identity["departmentName"] = ident["departmentName"]

            for inst in instances:
                if inst["role"] == "main_voucher" and main_hit is None:
                    main_hit = {"page_index": p_idx, "frame_index": f_idx, "frame_url": f_url, **inst}
                if inst["role"] == "management" and mgmt_hit is None:
                    mgmt_hit = {"page_index": p_idx, "frame_index": f_idx, "frame_url": f_url, **inst}

            frames_report.append(
                {
                    "frame_index": f_idx,
                    "url": f_url,
                    "identity": ident,
                    "accounting_date": date_info,
                    "spread_count": len(instances),
                    "spreads": instances,
                }
            )
        pages_report.append({"page_index": p_idx, "url": url, "title": title, "frames": frames_report})

    return {
        "site": site,
        "identity": identity,
        "main_voucher_found": main_hit is not None,
        "management_grid_found": mgmt_hit is not None,
        "main_voucher": main_hit,
        "management_grid": mgmt_hit,
        "pages": pages_report,
        "save_invoked": False,
    }


def save_probe_report(report: dict[str, Any]) -> Path:
    path = get_app_data_dir() / "probe_report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _find_voucher_targets(context):
    """Return (main_target, mgmt_target) where each is (page, frame, meta) or None."""
    main_target = None
    mgmt_target = None

    for page in context.pages:
        if _is_local_ui_page(page):
            continue
        for frame in page.frames:
            if not _ensure_bridge(frame):
                continue
            try:
                instances = frame.evaluate("() => window.__IMT_SPREAD__.describeInstances()")
            except Exception:
                continue
            for inst in instances:
                if inst["role"] == "main_voucher" and main_target is None:
                    main_target = (page, frame, inst)
                if inst["role"] == "management" and mgmt_target is None:
                    mgmt_target = (page, frame, inst)

    return main_target, mgmt_target


def _find_first_writable_row(frame, main_meta: dict[str, Any]) -> int:
    start_row = max(int(main_meta.get("headerRow", -1)) + 1, 0)
    acct_col = main_meta["headerMap"].get("account")
    if acct_col is None:
        return start_row
    rows = frame.evaluate(
        "([idx, sr, cnt]) => window.__IMT_SPREAD__.readRows(idx, sr, cnt)",
        [main_meta["index"], start_row, 20],
    )
    for row_obj in rows:
        cells = row_obj["cells"]
        acct_val = cells[acct_col].strip() if acct_col < len(cells) else ""
        if not acct_val:
            return int(row_obj["row"])
    return start_row


def _build_aligned_tsv(lines: list[VoucherLine], header_map: dict[str, int]) -> tuple[int, str]:
    """Align voucher line fields to the exact contiguous column positions of the live SpreadJS grid."""
    field_by_key = {
        "lineNo": lambda ln: ln.line_no,
        "account": lambda ln: ln.account,
        "costType": lambda ln: ln.cost_type,
        "subAccount": lambda ln: ln.sub_account,
        "debit": lambda ln: str(ln.debit),
        "credit": lambda ln: str(ln.credit),
        "description": lambda ln: ln.description,
        "evidence": lambda ln: ln.evidence,
        "department": lambda ln: ln.department,
        "costCenter": lambda ln: ln.cost_center,
        "vendor": lambda ln: ln.vendor,
    }
    col_to_key: dict[int, str] = {}
    for key, col in header_map.items():
        if key in field_by_key:
            col_to_key[int(col)] = key

    start_col = header_map.get("lineNo")
    if start_col is None:
        start_col = header_map["account"]
    end_col = max(col_to_key.keys())

    tsv_rows: list[str] = []
    for ln in lines:
        row_cells = []
        for c in range(start_col, end_col + 1):
            key = col_to_key.get(c)
            row_cells.append(field_by_key[key](ln) if key else "")
        tsv_rows.append("\t".join(row_cells))
    return start_col, "\r\n".join(tsv_rows)


def _enter_text(page, text: str) -> None:
    """Use IME-equivalent insert_text for Korean/Unicode, and key-by-key type for ASCII."""
    if text.isascii():
        page.keyboard.type(text, delay=20)
    else:
        page.keyboard.insert_text(text)


def _find_open_code_help_modal(context):
    """Return (page, frame, modal_info) if a SystemEver code-help modal with search input is open."""
    for p in context.pages:
        if _is_local_ui_page(p):
            continue
        for f in p.frames:
            if not _ensure_bridge(f):
                continue
            try:
                info = f.evaluate("() => window.__IMT_SPREAD__.findCodeHelpModal()")
            except Exception:
                info = None
            if info and info.get("found"):
                return p, f, info
    return None


def _dismiss_open_code_help_modals(context, max_attempts: int = 6) -> list[dict[str, str]]:
    """Detect and close any unexpected code-help modals (e.g. triggered by an invalid pasted code)."""
    dismissed: list[dict[str, str]] = []
    for _ in range(max_attempts):
        hit = _find_open_code_help_modal(context)
        if not hit:
            break
        mp, _mf, minfo = hit
        dismissed.append(
            {
                "title": str(minfo.get("title") or "코드도움"),
                "query": str(minfo.get("inputValue") or ""),
            }
        )
        mp.keyboard.press("Escape")
        time.sleep(0.3)
    return dismissed


def _is_bound_internal_code(val: str) -> bool:
    cleaned = str(val or "").replace(",", "").strip()
    return bool(cleaned) and cleaned != "0"


def _confirm_code_help_if_open(context, page, query: str, timeout_sec: float = 2.5) -> dict[str, Any]:
    """
    Wait briefly for a SystemEver code-help popup/dropdown and confirm the best matching row
    (exact match priority, then top-most matching row when multiple candidates exist).
    Returns: {"selected": bool, "ambiguous": bool, "multi_match": bool, "match_count": int, "candidates": list[str], "display": str}
    """
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        for p in context.pages:
            if _is_local_ui_page(p):
                continue
            for f in p.frames:
                if not _ensure_bridge(f):
                    continue
                try:
                    hit = f.evaluate(
                        "(q) => window.__IMT_SPREAD__.findCodeHelpTarget(q)",
                        query,
                    )
                except Exception:
                    hit = None
                if hit:
                    ox, oy = _frame_offset(f)
                    x, y = ox + float(hit["centerX"]), oy + float(hit["centerY"])
                    if not (math.isfinite(x) and math.isfinite(y)):
                        continue
                    p.mouse.dblclick(x, y)
                    time.sleep(0.35)
                    still_open = _find_open_code_help_modal(context)
                    if still_open:
                        mp, mf, minfo = still_open
                        mox, moy = _frame_offset(mf)
                        ar = minfo["applyRect"]
                        mp.mouse.click(mox + float(ar["centerX"]), moy + float(ar["centerY"]))
                        time.sleep(0.35)
                    return {
                        "selected": True,
                        "ambiguous": False,
                        "multi_match": bool(hit.get("multiMatch")),
                        "match_count": int(hit.get("matchCount") or 1),
                        "candidates": hit.get("candidates") or [],
                        "display": str(hit.get("display") or ""),
                    }
        time.sleep(0.2)
    return {"selected": False, "ambiguous": False, "multi_match": False, "match_count": 0, "candidates": [], "display": ""}


def _type_cell_with_code_help(
    context,
    page,
    frame,
    grid_index: int,
    row: int,
    col: int,
    value: str,
    expect_code_help: bool = True,
) -> dict[str, Any]:
    coords = _cell_page_coords(frame, grid_index, row, col)
    if not coords:
        return {"ok": False, "ambiguous": False, "multi_match": False, "match_count": 0, "not_found": True, "candidates": [], "display": ""}
    x, y = coords
    page.mouse.dblclick(x, y)
    time.sleep(0.45)

    ambiguous = False
    multi_match = False
    match_count = 0
    candidates: list[str] = []

    # Case A: Double-clicking opened SystemEver's code-help search modal immediately (e.g. "계정관리항목값")
    modal_hit = _find_open_code_help_modal(context) if expect_code_help else None
    if modal_hit:
        mp, mf, minfo = modal_hit
        mox, moy = _frame_offset(mf)
        ir = minfo["inputRect"]
        mp.mouse.click(mox + float(ir["centerX"]), moy + float(ir["centerY"]))
        time.sleep(0.1)
        mp.keyboard.press("Control+a")
        mp.keyboard.press("Backspace")
        _enter_text(mp, value)
        mp.keyboard.press("Enter")
        time.sleep(0.6)
        pick = _confirm_code_help_if_open(context, mp, value, timeout_sec=2.5)
        ambiguous = bool(pick.get("ambiguous"))
        multi_match = bool(pick.get("multi_match"))
        match_count = int(pick.get("match_count") or 0)
        candidates = pick.get("candidates") or []
        if _find_open_code_help_modal(context):
            mp.keyboard.press("Escape")
            time.sleep(0.25)
    else:
        # Case B: Inline cell editing -> type value + Enter -> confirm popup if opened
        page.keyboard.press("Control+a")
        _enter_text(page, value)
        page.keyboard.press("Enter")
        time.sleep(0.5)

        rows_now = frame.evaluate(
            "([idx, r]) => window.__IMT_SPREAD__.readRows(idx, r, 1)",
            [grid_index, row],
        )
        current = rows_now[0]["cells"][col] if rows_now and col < len(rows_now[0]["cells"]) else ""
        if _normalize(value) in _normalize(current):
            return {"ok": True, "ambiguous": False, "multi_match": False, "match_count": 1, "not_found": False, "candidates": [], "display": current}

        if expect_code_help:
            modal_after = _find_open_code_help_modal(context)
            if modal_after:
                mp, mf, minfo = modal_after
                if _normalize(minfo.get("inputValue", "")) != _normalize(value):
                    mox, moy = _frame_offset(mf)
                    ir = minfo["inputRect"]
                    mp.mouse.click(mox + float(ir["centerX"]), moy + float(ir["centerY"]))
                    time.sleep(0.1)
                    mp.keyboard.press("Control+a")
                    mp.keyboard.press("Backspace")
                    _enter_text(mp, value)
                    mp.keyboard.press("Enter")
                    time.sleep(0.6)
            pick = _confirm_code_help_if_open(context, page, value, timeout_sec=2.5)
            ambiguous = bool(pick.get("ambiguous"))
            multi_match = bool(pick.get("multi_match"))
            match_count = int(pick.get("match_count") or 0)
            candidates = pick.get("candidates") or []
            if _find_open_code_help_modal(context):
                page.keyboard.press("Escape")
                time.sleep(0.25)

    rows_after = frame.evaluate(
        "([idx, r]) => window.__IMT_SPREAD__.readRows(idx, r, 1)",
        [grid_index, row],
    )
    after_val = rows_after[0]["cells"][col] if rows_after and col < len(rows_after[0]["cells"]) else ""
    text_ok = _normalize(value) in _normalize(after_val)

    # Also check hidden internal code if present on this grid (e.g. 관리항목값내부코드 on SS_Rem_c)
    internal_ok = True
    try:
        ic = frame.evaluate(
            "([idx, r]) => window.__IMT_SPREAD__.readInternalCodes(idx, r, 1)",
            [grid_index, row],
        )
        if ic and ic.get("hasInternalColumns") and ic.get("rows"):
            mgmt_code = ic["rows"][0]["codes"].get("mgmtValue")
            if mgmt_code is not None:
                internal_ok = _is_bound_internal_code(mgmt_code)
    except Exception:
        pass

    ok = text_ok and internal_ok and not ambiguous
    return {
        "ok": ok,
        "ambiguous": ambiguous,
        "multi_match": multi_match,
        "match_count": match_count,
        "not_found": (not ok and not ambiguous),
        "candidates": candidates,
        "display": after_val,
    }


def _fill_accounting_date(page, frame, accounting_date: str) -> dict[str, Any]:
    info = frame.evaluate("() => window.__IMT_SPREAD__.findAccountingDateRect()")
    if not info or not info.get("found"):
        return {"ok": False, "note": "회계일 입력란을 자동 식별하지 못했습니다."}

    digits_only = "".join(ch for ch in str(accounting_date) if ch.isdigit())
    attempts = [accounting_date] + ([digits_only] if digits_only and digits_only != accounting_date else [])
    ox, oy = _frame_offset(frame)
    x, y = ox + float(info["centerX"]), oy + float(info["centerY"])

    after_val = ""
    for candidate in attempts:
        page.mouse.click(x, y)
        time.sleep(0.12)
        page.keyboard.press("Control+a")
        page.keyboard.press("Backspace")
        time.sleep(0.05)
        _enter_text(page, candidate)
        page.keyboard.press("Tab")
        time.sleep(0.25)
        after = frame.evaluate("() => window.__IMT_SPREAD__.findAccountingDateRect()")
        after_val = after.get("value", "") if after else ""
        if _normalize(accounting_date) in _normalize(after_val):
            return {"ok": True, "value": after_val, "note": f"회계일 입력 완료 ({after_val})"}

    return {"ok": False, "value": after_val, "note": f"회계일 확인 필요(요청: {accounting_date}, 현재값: {after_val})"}


def fill_voucher_in_context(context, req: FillVoucherRequest) -> dict[str, Any]:
    """
    Execute the full safe ERP voucher input flow:
      1) Accounting date (회계일)
      2) Main voucher grid (TSV paste + vendor verification/repair)
      3) Row-by-row double-click -> bottom-right 관리항목정보 (거래처 + 프로젝트번호 코드도움)
    NEVER invokes ERP Save or Approval Submit.
    """
    if not req.voucher_lines:
        raise ValueError("입력할 전표 행이 없습니다.")

    main_target, mgmt_target = _find_voucher_targets(context)
    if main_target is None:
        raise RuntimeError(
            "현재 열린 Edge 화면에서 SystemEver '전표입력' SpreadJS 그리드를 찾지 못했습니다. "
            "로그인 후 회계 → [ESS회계] → 전표입력 탭을 열어주세요."
        )

    page, main_frame, main_meta = main_target
    try:
        page.bring_to_front()
    except Exception:
        pass

    steps: list[dict[str, Any]] = []
    warnings: list[str] = []
    invalid_fields: list[str] = []
    project_candidates: list[str] = []
    error_summary = ""

    # Step 0: Guard saved vouchers & clear existing unsaved rows when overwrite mode is enabled
    if req.clear_existing_rows:
        try:
            summary = main_frame.evaluate("() => window.__IMT_SPREAD__.readVoucherSummary()") or {}
        except Exception:
            summary = {}
        slip_no = str(summary.get("slipNo") or "").strip()
        if slip_no:
            msg = (
                f"이미 저장된 전표(전표번호: {slip_no})가 열려 있습니다. "
                "새 정산을 입력하려면 오른쪽 ERP 상단 [신규]를 누르거나 저장된 전표를 정리한 뒤 다시 1단계를 실행하세요."
            )
            return {
                "success": False,
                "steps": [
                    {
                        "step": "저장 전표 보호 확인",
                        "ok": False,
                        "detail": f"이미 저장된 전표({slip_no}) 보호 — 덮어쓰기 중단",
                    }
                ],
                "management_results": [],
                "warnings": [msg],
                "invalid_fields": [],
                "project_candidates": [],
                "error_summary": msg,
                "save_invoked": False,
                "note": msg,
            }

        clear_res = _clear_existing_unsaved_rows(context, page, main_frame, main_meta)
        if not clear_res["ok"]:
            msg = clear_res["note"]
            return {
                "success": False,
                "steps": [
                    {
                        "step": "기존 미저장 행 초기화",
                        "ok": False,
                        "detail": msg,
                    }
                ],
                "management_results": [],
                "warnings": [msg],
                "invalid_fields": [],
                "project_candidates": [],
                "error_summary": msg,
                "save_invoked": False,
                "note": msg,
            }
        if clear_res["deleted"] > 0:
            steps.append(
                {
                    "step": "기존 미저장 행 초기화",
                    "ok": True,
                    "detail": clear_res["note"],
                }
            )

    # Step 1: Accounting date
    date_res = _fill_accounting_date(page, main_frame, req.accounting_date)
    steps.append({"step": "회계일", "ok": date_res["ok"], "detail": date_res["note"]})
    if not date_res["ok"]:
        warnings.append(date_res["note"])

    # Step 2: Main grid paste (matching proven Excel -> Ctrl+V workflow)
    header_map: dict[str, int] = main_meta["headerMap"]
    if req.clear_existing_rows:
        start_row = max(int(main_meta.get("headerRow", -1)) + 1, 0)
    else:
        start_row = _find_first_writable_row(main_frame, main_meta)
    start_col, tsv = _build_aligned_tsv(req.voucher_lines, header_map)

    paste_popups: list[dict[str, str]] = []
    if req.paste_mode in ("auto", "tsv_paste"):
        copied = _set_windows_clipboard(tsv)
        if not copied:
            main_frame.evaluate("(txt) => window.__IMT_SPREAD__.copyTextViaTextarea(txt)", tsv)
        coords = _cell_page_coords(main_frame, main_meta["index"], start_row, start_col)
        if not coords:
            raise RuntimeError("전표입력 메인 그리드의 시작 셀 좌표를 계산하지 못했습니다.")
        page.mouse.click(coords[0], coords[1])
        time.sleep(0.2)
        page.keyboard.press("Control+v")
        time.sleep(0.65)

        # Immediately detect & dismiss any code-help popup triggered by an invalid pasted code
        paste_popups = _dismiss_open_code_help_modals(context)

        # Fallback if OS clipboard paste was blocked (e.g., DLP / headless sandbox)
        check_rows = main_frame.evaluate(
            "([idx, sr, cnt]) => window.__IMT_SPREAD__.readRows(idx, sr, cnt)",
            [main_meta["index"], start_row, 1],
        )
        acct_col_check = header_map.get("account")
        first_acct = (
            check_rows[0]["cells"][acct_col_check]
            if (check_rows and acct_col_check is not None and acct_col_check < len(check_rows[0]["cells"]))
            else ""
        )
        if not first_acct:
            main_frame.evaluate(
                "([idx, txt]) => window.__IMT_SPREAD__.dispatchPasteEvent(idx, txt)",
                [main_meta["index"], tsv],
            )
            time.sleep(0.55)
            paste_popups.extend(_dismiss_open_code_help_modals(context))

    # Read back pasted rows and verify / repair vendor column (4칸 다 사용자 이름)
    pasted_rows = main_frame.evaluate(
        "([idx, sr, cnt]) => window.__IMT_SPREAD__.readRows(idx, sr, cnt)",
        [main_meta["index"], start_row, len(req.voucher_lines)],
    )
    acct_col = header_map.get("account")
    vendor_col = header_map.get("vendor")
    pasted_ok_count = 0
    for offset, line in enumerate(req.voucher_lines):
        row_idx = start_row + offset
        row_cells = pasted_rows[offset]["cells"] if offset < len(pasted_rows) else []
        acct_now = row_cells[acct_col] if (acct_col is not None and acct_col < len(row_cells)) else ""
        if acct_now:
            pasted_ok_count += 1

        if vendor_col is not None and req.employee_name:
            vendor_now = row_cells[vendor_col] if vendor_col < len(row_cells) else ""
            if _normalize(req.employee_name) not in _normalize(vendor_now):
                _type_cell_with_code_help(
                    context,
                    page,
                    main_frame,
                    main_meta["index"],
                    row_idx,
                    vendor_col,
                    req.employee_name,
                    expect_code_help=True,
                )

    # Immediate internal code binding verification on SS_Row_c (costCenter, department, vendor, account)
    internal_info = main_frame.evaluate(
        "([idx, sr, cnt]) => window.__IMT_SPREAD__.readInternalCodes(idx, sr, cnt)",
        [main_meta["index"], start_row, len(req.voucher_lines)],
    )
    cost_center_invalid = False
    dept_invalid = False
    vendor_invalid = False

    cost_center_col = header_map.get("costCenter")
    if internal_info and internal_info.get("hasInternalColumns"):
        for offset, line in enumerate(req.voucher_lines):
            if offset >= len(internal_info["rows"]):
                break
            codes = internal_info["rows"][offset]["codes"]
            row_cells = pasted_rows[offset]["cells"] if offset < len(pasted_rows) else []
            cc_actual = row_cells[cost_center_col] if (cost_center_col is not None and cost_center_col < len(row_cells)) else ""
            if line.cost_center:
                if "costCenter" in codes and not _is_bound_internal_code(codes["costCenter"]):
                    cost_center_invalid = True
                elif cc_actual and _normalize(line.cost_center) not in _normalize(cc_actual):
                    cost_center_invalid = True
            if line.department and "department" in codes and not _is_bound_internal_code(codes["department"]):
                dept_invalid = True
            if line.vendor and "vendor" in codes and not _is_bound_internal_code(codes["vendor"]):
                vendor_invalid = True

    seen_popups: set[tuple[str, str]] = set()
    for pop in paste_popups:
        title = pop["title"]
        query = pop["query"]
        if (title, query) not in seen_popups:
            seen_popups.add((title, query))
            warnings.append(f"붙여넣기 중 코드도움 팝업 발생({title}: '{query}') — 팝업을 자동 닫기 처리했습니다.")
        if "코스트센터" in title or "프로젝트" in title:
            cost_center_invalid = True
        elif "부서" in title:
            dept_invalid = True
        elif "거래처" in title:
            vendor_invalid = True

    if cost_center_invalid:
        bad_cc = req.voucher_lines[0].cost_center or req.project_code
        invalid_fields.append("projectCode")
        msg = f"코스트센터(프로젝트코드) '{bad_cc}'가 ERP에 등록되어 있지 않습니다 (내부코드 미바인딩)."
        warnings.append(msg)
        error_summary = msg
    if dept_invalid:
        bad_dept = req.voucher_lines[0].department
        invalid_fields.append("departmentName")
        msg = f"귀속부서 '{bad_dept}'가 ERP에 등록되어 있지 않습니다 (내부코드 미바인딩)."
        warnings.append(msg)
        if not error_summary:
            error_summary = msg
    if vendor_invalid:
        invalid_fields.append("employeeName")
        msg = f"거래처(사원) '{req.employee_name}'의 내부코드가 바인딩되지 않았습니다."
        warnings.append(msg)
        if not error_summary:
            error_summary = msg

    main_grid_ok = (pasted_ok_count == len(req.voucher_lines)) and not (cost_center_invalid or dept_invalid or vendor_invalid)
    main_detail = f"{pasted_ok_count}/{len(req.voucher_lines)}행 입력 완료 (시작 행 {start_row + 1})"
    if cost_center_invalid:
        main_detail = f"코스트센터 '{req.voucher_lines[0].cost_center}' 미등록 (내부코드=0)"
    elif dept_invalid:
        main_detail = f"귀속부서 '{req.voucher_lines[0].department}' 미등록 (내부코드=0)"
    elif vendor_invalid:
        main_detail = f"거래처 '{req.employee_name}' 내부코드 미바인딩"

    steps.append(
        {
            "step": f"메인 그리드 {len(req.voucher_lines)}행 입력 및 내부코드 검증",
            "ok": main_grid_ok,
            "detail": main_detail,
        }
    )

    # Step 3: Row-by-row double-click -> 하단 관리항목정보 (거래처 + 프로젝트번호) with Fail-Fast!
    mgmt_results: list[dict[str, Any]] = []
    if req.fill_management and pasted_ok_count > 0:
        desc_col = header_map.get("description", header_map.get("account", start_col))
        project_failed_fast = False
        fail_fast_reason = ""

        for offset, line in enumerate(req.voucher_lines):
            row_idx = start_row + offset
            if project_failed_fast:
                mgmt_results.append(
                    {
                        "line_no": line.line_no,
                        "row": row_idx,
                        "vendor_ok": not vendor_invalid,
                        "project_ok": False,
                        "project_display": "",
                        "note": fail_fast_reason,
                    }
                )
                steps.append(
                    {
                        "step": f"행 {line.line_no} 관리항목",
                        "ok": False,
                        "detail": f"조기 중단 — {fail_fast_reason}",
                    }
                )
                continue

            row_report: dict[str, Any] = {
                "line_no": line.line_no,
                "row": row_idx,
                "vendor_ok": False,
                "project_ok": False,
                "project_display": "",
                "note": "",
            }

            click_coords = _cell_page_coords(main_frame, main_meta["index"], row_idx, desc_col)
            if not click_coords:
                row_report["note"] = "메인 행 좌표 계산 실패"
                mgmt_results.append(row_report)
                continue

            page.mouse.dblclick(click_coords[0], click_coords[1])
            time.sleep(0.55)

            _, mgmt_target = _find_voucher_targets(context)
            if mgmt_target is None:
                row_report["note"] = "하단 '관리항목정보' 그리드를 찾지 못했습니다."
                mgmt_results.append(row_report)
                continue

            mgmt_page, mgmt_frame, mgmt_meta = mgmt_target
            m_map = mgmt_meta["headerMap"]
            item_col = m_map.get("mgmtItem", 0)
            val_col = m_map.get("mgmtValue", 1)
            m_start = max(int(mgmt_meta.get("headerRow", -1)) + 1, 0)
            m_rows = mgmt_frame.evaluate(
                "([idx, sr, cnt]) => window.__IMT_SPREAD__.readRows(idx, sr, cnt)",
                [mgmt_meta["index"], m_start, 15],
            )

            vendor_row_idx = None
            proj_row_idx = None
            for mr in m_rows:
                cells = mr["cells"]
                label = _normalize(cells[item_col] if item_col < len(cells) else "")
                if "거래처" in label and vendor_row_idx is None:
                    vendor_row_idx = int(mr["row"])
                elif ("프로젝트" in label or "pjt" in label) and proj_row_idx is None:
                    proj_row_idx = int(mr["row"])

            if vendor_row_idx is not None and req.employee_name:
                cur_vendor = next(
                    (mr["cells"][val_col] for mr in m_rows if mr["row"] == vendor_row_idx and val_col < len(mr["cells"])),
                    "",
                )
                if _normalize(req.employee_name) in _normalize(cur_vendor):
                    row_report["vendor_ok"] = True
                else:
                    vres = _type_cell_with_code_help(
                        context, mgmt_page, mgmt_frame, mgmt_meta["index"], vendor_row_idx, val_col, req.employee_name, True
                    )
                    row_report["vendor_ok"] = bool(vres["ok"])
            else:
                row_report["vendor_ok"] = True

            if proj_row_idx is not None and req.project_code:
                cur_proj = next(
                    (mr["cells"][val_col] for mr in m_rows if mr["row"] == proj_row_idx and val_col < len(mr["cells"])),
                    "",
                )
                if _normalize(req.project_code) in _normalize(cur_proj):
                    row_report["project_ok"] = True
                    row_report["project_display"] = cur_proj
                else:
                    pres = _type_cell_with_code_help(
                        context, mgmt_page, mgmt_frame, mgmt_meta["index"], proj_row_idx, val_col, req.project_code, True
                    )
                    row_report["project_ok"] = bool(pres["ok"])
                    row_report["project_display"] = pres.get("display") or ""
                    if pres["ok"] and pres.get("multi_match"):
                        mc = int(pres.get("match_count") or len(pres.get("candidates") or []))
                        if not project_candidates and pres.get("candidates"):
                            project_candidates = pres["candidates"]
                        row_report["note"] = f"후보 {mc}건 중 최상단 자동 선택"
                        notice = f"프로젝트 '{req.project_code}' 검색 결과 {mc}건 중 최상단({row_report['project_display']})을 자동 선택했습니다."
                        if notice not in warnings:
                            warnings.append(notice)
                    elif not pres["ok"]:
                        if "projectCode" not in invalid_fields:
                            invalid_fields.append("projectCode")
                        fail_fast_reason = f"ERP 프로젝트 목록에서 '{req.project_code}'를 찾지 못했습니다."
                        row_report["note"] = fail_fast_reason
                        if not error_summary:
                            error_summary = fail_fast_reason
                        warnings.append(fail_fast_reason)
                        project_failed_fast = True
            else:
                row_report["project_ok"] = True
                row_report["note"] = "프로젝트번호 항목 없음"

            mgmt_results.append(row_report)
            proj_label = row_report["project_display"] or ("OK" if row_report["project_ok"] else (row_report["note"] or "확인필요"))
            if row_report["project_ok"] and row_report["note"] and "최상단" in row_report["note"]:
                proj_label = f"{proj_label} ({row_report['note']})"
            steps.append(
                {
                    "step": f"행 {line.line_no} 관리항목",
                    "ok": bool(row_report["vendor_ok"] and row_report["project_ok"]),
                    "detail": f"거래처={'OK' if row_report['vendor_ok'] else '확인필요'}, 프로젝트={proj_label}",
                }
            )

    all_ok = all(s["ok"] for s in steps)
    return {
        "success": all_ok,
        "steps": steps,
        "management_results": mgmt_results,
        "warnings": warnings,
        "invalid_fields": invalid_fields,
        "project_candidates": project_candidates,
        "error_summary": error_summary,
        "save_invoked": False,
        "note": (
            "입력 완료! ERP 탭에서 차변·대변·관리항목을 확인한 뒤 [저장]과 [결재상신]은 직접 클릭하세요."
            if all_ok
            else (error_summary or "일부 항목을 확인해 주세요. 저장하지 말고 빨간색 표시 항목을 수정한 뒤 다시 시도하세요.")
        ),
    }


def _is_approval_dialog_open(page) -> bool:
    """Return True if SystemEver's electronic approval modal (#devDlgArea) is visibly open."""
    try:
        return bool(
            page.evaluate("""() => {
                const dlg = document.querySelector('#devDlgArea, .devDlgArea');
                if (!dlg) return false;
                const st = getComputedStyle(dlg);
                if (st.display === 'none' || st.visibility === 'hidden') return false;
                const r = dlg.getBoundingClientRect();
                return r.width > 120 && r.height > 120;
            }""")
        )
    except Exception:
        return False


def prepare_new_voucher_in_context(context) -> dict[str, Any]:
    """
    When the user starts a consecutive settlement ('새 정산'):
      - If the approval modal (#devDlgArea) is still open, NEVER close it (warn user cleanly).
      - If a previously saved voucher (#txtSlipMstID_txt != '') is loaded, click toolbar '신규'(type=11)
        so the right ERP immediately prepares a fresh blank voucher for the next entry.
      - If already blank/unsaved, leave as-is (Step 1 overwrite handles any unsaved rows).
    """
    main_target, _ = _find_voucher_targets(context)
    if main_target is None:
        return {"ok": True, "action": "erp_not_open", "message": "좌측 입력란을 초기화했습니다."}

    page, main_frame, _ = main_target
    if _is_approval_dialog_open(page):
        return {
            "ok": True,
            "action": "approval_open",
            "message": "좌측 입력란을 초기화했습니다. 오른쪽 결재상신 창을 먼저 완료하거나 닫은 뒤 진행하세요.",
        }

    try:
        summary = main_frame.evaluate("() => window.__IMT_SPREAD__.readVoucherSummary()") or {}
    except Exception:
        summary = {}
    slip_no = str(summary.get("slipNo") or "").strip()
    if not slip_no:
        return {"ok": True, "action": "already_blank", "message": "새 정산 입력 준비 완료!"}

    clicked = _click_toolbar_button(main_frame, 11, "신규")
    if not clicked:
        return {
            "ok": False,
            "action": "new_click_failed",
            "prev_slip_no": slip_no,
            "message": f"이전 전표({slip_no})가 열려 있습니다. 오른쪽 ERP 상단 [신규] 버튼을 눌러주세요.",
        }

    deadline = time.time() + 4.0
    cleared = False
    while time.time() < deadline:
        _confirm_row_delete_dialog(page, timeout_sec=0.35)
        time.sleep(0.25)
        try:
            after = main_frame.evaluate("() => window.__IMT_SPREAD__.readVoucherSummary()") or {}
        except Exception:
            after = {}
        if not str(after.get("slipNo") or "").strip():
            cleared = True
            break

    if cleared:
        return {
            "ok": True,
            "action": "clicked_new",
            "prev_slip_no": slip_no,
            "message": f"이전 전표({slip_no})를 정리하고 오른쪽 ERP를 새 빈 전표로 준비했습니다.",
        }
    return {
        "ok": False,
        "action": "still_loaded",
        "prev_slip_no": slip_no,
        "message": f"이전 전표({slip_no})가 아직 열려 있습니다. 오른쪽 ERP 상단 [신규]를 확인해 주세요.",
    }
