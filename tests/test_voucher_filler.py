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
