from __future__ import annotations

import ctypes
import json
import time
from pathlib import Path
from typing import Any

from core.models import FillVoucherRequest, VoucherLine
from core.preferences import get_app_data_dir

BRIDGE_JS = (Path(__file__).resolve().parent / "spread_bridge.js").read_text(encoding="utf-8")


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
    return ox + float(rect["centerX"]), oy + float(rect["centerY"])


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


def _confirm_code_help_if_open(context, page, query: str, timeout_sec: float = 2.5) -> bool:
    """Wait briefly for a SystemEver code-help popup/dropdown and confirm the row matching `query`."""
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
                    p.mouse.dblclick(x, y)
                    time.sleep(0.35)
                    # If SystemEver modal is still open after double-click, click "적용" button
                    still_open = _find_open_code_help_modal(context)
                    if still_open:
                        mp, mf, minfo = still_open
                        mox, moy = _frame_offset(mf)
                        ar = minfo["applyRect"]
                        mp.mouse.click(mox + float(ar["centerX"]), moy + float(ar["centerY"]))
                        time.sleep(0.35)
                    return True
        time.sleep(0.2)
    return False


def _type_cell_with_code_help(
    context,
    page,
    frame,
    grid_index: int,
    row: int,
    col: int,
    value: str,
    expect_code_help: bool = True,
) -> bool:
    coords = _cell_page_coords(frame, grid_index, row, col)
    if not coords:
        return False
    x, y = coords
    page.mouse.dblclick(x, y)
    time.sleep(0.45)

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
        _confirm_code_help_if_open(context, mp, value, timeout_sec=3.0)
        # Close stray modal with Escape if it somehow stayed open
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
            return True

        if expect_code_help:
            # If typing + Enter opened a SystemEver search modal (e.g., partial match), re-search cleanly if needed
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
            _confirm_code_help_if_open(context, page, value, timeout_sec=2.5)
            if _find_open_code_help_modal(context):
                page.keyboard.press("Escape")
                time.sleep(0.25)

    rows_after = frame.evaluate(
        "([idx, r]) => window.__IMT_SPREAD__.readRows(idx, r, 1)",
        [grid_index, row],
    )
    after_val = rows_after[0]["cells"][col] if rows_after and col < len(rows_after[0]["cells"]) else ""
    return _normalize(value) in _normalize(after_val)


def _fill_accounting_date(page, frame, accounting_date: str) -> dict[str, Any]:
    info = frame.evaluate("() => window.__IMT_SPREAD__.findAccountingDateRect()")
    if not info or not info.get("found"):
        return {"ok": False, "note": "회계일 입력란을 자동 식별하지 못했습니다."}
    ox, oy = _frame_offset(frame)
    x, y = ox + float(info["centerX"]), oy + float(info["centerY"])
    page.mouse.click(x, y)
    time.sleep(0.1)
    page.keyboard.press("Control+a")
    _enter_text(page, accounting_date)
    page.keyboard.press("Tab")
    time.sleep(0.15)
    after = frame.evaluate("() => window.__IMT_SPREAD__.findAccountingDateRect()")
    after_val = after.get("value", "") if after else ""
    ok = _normalize(accounting_date) in _normalize(after_val)
    return {"ok": ok, "value": after_val, "note": "회계일 입력 완료" if ok else f"회계일 확인 필요(현재값: {after_val})"}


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

    # Step 1: Accounting date
    date_res = _fill_accounting_date(page, main_frame, req.accounting_date)
    steps.append({"step": "회계일", "ok": date_res["ok"], "detail": date_res["note"]})
    if not date_res["ok"]:
        warnings.append(date_res["note"])

    # Step 2: Main grid paste (matching proven Excel -> Ctrl+V workflow)
    header_map: dict[str, int] = main_meta["headerMap"]
    start_row = _find_first_writable_row(main_frame, main_meta)
    start_col, tsv = _build_aligned_tsv(req.voucher_lines, header_map)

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
        time.sleep(0.55)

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

    steps.append(
        {
            "step": f"메인 그리드 {len(req.voucher_lines)}행 입력",
            "ok": pasted_ok_count == len(req.voucher_lines),
            "detail": f"{pasted_ok_count}/{len(req.voucher_lines)}행 확인 완료 (시작 행 {start_row + 1})",
        }
    )

    # Step 3: Row-by-row double-click -> 하단 관리항목정보 (거래처 + 프로젝트번호)
    mgmt_results: list[dict[str, Any]] = []
    if req.fill_management:
        desc_col = header_map.get("description", header_map.get("account", start_col))
        for offset, line in enumerate(req.voucher_lines):
            row_idx = start_row + offset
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
                    row_report["vendor_ok"] = _type_cell_with_code_help(
                        context, mgmt_page, mgmt_frame, mgmt_meta["index"], vendor_row_idx, val_col, req.employee_name, True
                    )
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
                    ok = _type_cell_with_code_help(
                        context, mgmt_page, mgmt_frame, mgmt_meta["index"], proj_row_idx, val_col, req.project_code, True
                    )
                    row_report["project_ok"] = ok
                    after_rows = mgmt_frame.evaluate(
                        "([idx, r]) => window.__IMT_SPREAD__.readRows(idx, r, 1)",
                        [mgmt_meta["index"], proj_row_idx],
                    )
                    if after_rows and val_col < len(after_rows[0]["cells"]):
                        row_report["project_display"] = after_rows[0]["cells"][val_col]
            else:
                row_report["project_ok"] = True
                row_report["note"] = "프로젝트번호 항목 없음"

            mgmt_results.append(row_report)
            steps.append(
                {
                    "step": f"행 {line.line_no} 관리항목",
                    "ok": bool(row_report["vendor_ok"] and row_report["project_ok"]),
                    "detail": f"거래처={'OK' if row_report['vendor_ok'] else '확인필요'}, 프로젝트={row_report['project_display'] or ('OK' if row_report['project_ok'] else '확인필요')}",
                }
            )

    all_ok = all(s["ok"] for s in steps)
    return {
        "success": all_ok,
        "steps": steps,
        "management_results": mgmt_results,
        "warnings": warnings,
        "save_invoked": False,
        "note": "입력 완료! 화면의 차변·대변·관리항목을 확인한 뒤 [저장]과 [결재상신]은 직접 클릭하세요.",
    }
