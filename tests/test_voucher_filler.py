from __future__ import annotations

from datetime import date, time
from pathlib import Path

from playwright.sync_api import sync_playwright

from core.calculator import calculate_settlement
from core.models import FillVoucherRequest, SettlementDraft
from erp.voucher_filler import fill_voucher_in_context, inspect_context


def test_playwright_fills_iframe_spreadjs_and_management_code_help():
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")
    draft = SettlementDraft(
        kind="field_work",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 17),
        end_date=date(2026, 12, 17),
        departure_time=time(14, 0),
        arrival_time=time(18, 0),
        destination="한국항공우주연구원(대전)",
        project_name="위성간 라우팅 시험장치",
        project_code="CKS-26-002",
        result="납품 및 검수",
        distance_km=60,
        fuel_type="휘발유·경유",
        fuel_unit_price=1852,
    )
    calc = calculate_settlement(draft)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_content(fixture_html, wait_until="load")

        # 1) Inspect across nested iframe
        diag = inspect_context(context)
        assert diag["main_voucher_found"] is True
        assert diag["management_grid_found"] is True
        assert diag["identity"]["employeeName"] == "김진수"
        assert diag["identity"]["departmentName"] == "위성사업"
        assert diag["save_invoked"] is False

        # 2) Run full 4-row fill + vendor repair + row-by-row management code-help selection
        req = FillVoucherRequest(
            accounting_date=calc.accounting_date,
            employee_name="김진수",
            project_code="CKS-26-002",
            voucher_lines=calc.voucher_lines,
            fill_management=True,
        )
        res = fill_voucher_in_context(context, req)
        assert res["save_invoked"] is False
        assert res["success"] is True, res

        # 3) Verify state directly inside the iframe
        iframe = page.frames[1]
        assert iframe.locator("#txtAccDate").input_value() == "2026-12-17"
        assert iframe.evaluate("() => window.__SAVE_CLICKED__") is False

        # Verify all 4 rows in main grid (including repaired vendor cell on row 1)
        main_data = iframe.evaluate("() => document.getElementById('mainSpread').__sheet._data.slice(0, 4)")
        assert [r[0] for r in main_data] == ["0001", "0002", "0003", "0004"]
        assert [r[10] for r in main_data] == ["김진수", "김진수", "김진수", "김진수"]

        # Verify all 4 rows got 관리항목정보 거래처 + 프로젝트번호 from code-help popup
        mgmt_store = iframe.evaluate("() => window.__MGMT_BY_ROW__")
        for r_key in ("0", "1", "2", "3"):
            assert mgmt_store[r_key]["vendor"] == "김진수"
            assert mgmt_store[r_key]["project"] == "위성간라우팅_CKS-26-002"

        browser.close()


def test_multi_match_project_selects_topmost_and_multiday_trip_uses_end_date():
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")
    draft = SettlementDraft(
        kind="business_trip",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 10),
        end_date=date(2026, 12, 12),
        departure_time=time(9, 0),
        arrival_time=time(18, 0),
        destination="대전",
        project_name="PPP 테스트",
        project_code="PPP",
        result="출장 업무",
        accommodation_region="기타지역",
        distance_km=60,
        fuel_type="휘발유·경유",
        fuel_unit_price=1852,
    )
    calc = calculate_settlement(draft)
    # Multi-day business trip MUST use end_date (last day) as accounting_date
    assert calc.accounting_date == "2026-12-12"

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_content(fixture_html, wait_until="load")

        req = FillVoucherRequest(
            accounting_date=calc.accounting_date,
            employee_name="김진수",
            project_code="PPP",
            voucher_lines=calc.voucher_lines,
            fill_management=True,
        )
        res = fill_voucher_in_context(context, req)
        assert res["save_invoked"] is False
        assert res["success"] is True, res
        assert any("최상단" in w for w in res["warnings"])

        iframe = page.frames[1]
        assert iframe.locator("#txtAccDate").input_value() == "2026-12-12"
        mgmt_store = iframe.evaluate("() => window.__MGMT_BY_ROW__")
        for r_key in ("0", "1", "2", "3"):
            assert mgmt_store[r_key]["project"] == "PPP_최상단프로젝트"

        browser.close()


def test_rerun_step1_clears_existing_unsaved_rows_and_overwrites_from_row1():
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")
    draft1 = SettlementDraft(
        kind="field_work",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 17),
        end_date=date(2026, 12, 17),
        departure_time=time(14, 0),
        arrival_time=time(18, 0),
        destination="대전",
        project_name="위성간 라우팅",
        project_code="CKS-26-002",
        result="1차 입력",
        distance_km=60,
        fuel_type="휘발유·경유",
        fuel_unit_price=1852,
    )
    calc1 = calculate_settlement(draft1)
    assert len(calc1.voucher_lines) == 4

    # Edit draft to a meal-only 2-row draft with different date & project
    draft2 = SettlementDraft(
        kind="field_work",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 24),
        end_date=date(2026, 12, 24),
        departure_time=time(10, 0),
        arrival_time=time(17, 0),
        destination="판교",
        project_name="PPP 테스트",
        project_code="PPP",
        result="수정 후 재입력",
        distance_km=0,
        fuel_type="휘발유·경유",
        fuel_unit_price=0,
    )
    calc2 = calculate_settlement(draft2)
    assert len(calc2.voucher_lines) == 2

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_content(fixture_html, wait_until="load")

        # 1st run: 4 rows
        res1 = fill_voucher_in_context(
            context,
            FillVoucherRequest(
                accounting_date=calc1.accounting_date,
                employee_name="김진수",
                project_code="CKS-26-002",
                voucher_lines=calc1.voucher_lines,
                fill_management=True,
                clear_existing_rows=True,
            ),
        )
        assert res1["success"] is True, res1
        assert res1["save_invoked"] is False

        # 2nd run after editing draft: MUST clear old 4 rows and write only new 2 rows at rows 0..1
        res2 = fill_voucher_in_context(
            context,
            FillVoucherRequest(
                accounting_date=calc2.accounting_date,
                employee_name="김진수",
                project_code="PPP",
                voucher_lines=calc2.voucher_lines,
                fill_management=True,
                clear_existing_rows=True,
            ),
        )
        assert res2["success"] is True, res2
        assert res2["save_invoked"] is False
        assert any(s["step"] == "기존 미저장 행 초기화" and s["ok"] for s in res2["steps"]), res2["steps"]

        iframe = page.frames[1]
        assert iframe.locator("#txtAccDate").input_value() == "2026-12-24"
        main_data = iframe.evaluate("() => document.getElementById('mainSpread').__sheet._data.slice(0, 6)")
        assert [r[0] for r in main_data[:2]] == ["0001", "0002"]
        # Old rows 2..5 MUST be completely empty (not appended!)
        for r in main_data[2:]:
            assert all(cell == "" for cell in r), f"Expected empty row after overwrite, got {r}"
        assert iframe.locator("#fltDrAmt_flt").input_value() == "12,000"
        assert iframe.locator("#fltCrAmt_flt").input_value() == "12,000"
        assert iframe.locator("#fltBalance_flt").input_value() == "0"
        mgmt_store = iframe.evaluate("() => window.__MGMT_BY_ROW__")
        assert mgmt_store["0"]["project"] == "PPP_최상단프로젝트"
        assert mgmt_store["1"]["project"] == "PPP_최상단프로젝트"

        browser.close()


def test_saved_voucher_is_protected_from_overwrite():
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")
    draft = SettlementDraft(
        kind="field_work",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 24),
        end_date=date(2026, 12, 24),
        departure_time=time(10, 0),
        arrival_time=time(17, 0),
        destination="판교",
        project_name="테스트",
        project_code="CKS-26-002",
        result="저장 보호 테스트",
        distance_km=0,
        fuel_type="휘발유·경유",
        fuel_unit_price=0,
    )
    calc = calculate_settlement(draft)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_content(fixture_html, wait_until="load")

        # Simulate already-saved voucher with slip number issued
        iframe = page.frames[1]
        iframe.evaluate("() => { document.getElementById('txtSlipMstID_txt').value = '20261224-00001'; }")

        res = fill_voucher_in_context(
            context,
            FillVoucherRequest(
                accounting_date=calc.accounting_date,
                employee_name="김진수",
                project_code="CKS-26-002",
                voucher_lines=calc.voucher_lines,
                fill_management=True,
                clear_existing_rows=True,
            ),
        )
        assert res["success"] is False
        assert res["save_invoked"] is False
        assert "20261224-00001" in res["error_summary"]
        assert any(s["step"] == "저장 전표 보호 확인" and not s["ok"] for s in res["steps"])

        browser.close()


def test_clear_existing_rows_false_appends_below_existing_rows():
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")
    draft = SettlementDraft(
        kind="field_work",
        employee_name="김진수",
        department_name="위성사업",
        start_date=date(2026, 12, 24),
        end_date=date(2026, 12, 24),
        departure_time=time(10, 0),
        arrival_time=time(17, 0),
        destination="판교",
        project_name="테스트",
        project_code="CKS-26-002",
        result="이어붙이기 테스트",
        distance_km=0,
        fuel_type="휘발유·경유",
        fuel_unit_price=0,
    )
    calc = calculate_settlement(draft)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_content(fixture_html, wait_until="load")

        req = FillVoucherRequest(
            accounting_date=calc.accounting_date,
            employee_name="김진수",
            project_code="CKS-26-002",
            voucher_lines=calc.voucher_lines,
            fill_management=False,
            clear_existing_rows=False,
        )
        res1 = fill_voucher_in_context(context, req)
        res2 = fill_voucher_in_context(context, req)
        assert res1["success"] is True and res2["success"] is True

        iframe = page.frames[1]
        main_data = iframe.evaluate("() => document.getElementById('mainSpread').__sheet._data.slice(0, 4)")
        assert [r[0] for r in main_data] == ["0001", "0002", "0001", "0002"]
        assert iframe.locator("#fltDrAmt_flt").input_value() == "24,000"

        browser.close()
