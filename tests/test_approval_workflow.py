from __future__ import annotations

from datetime import date, time
from pathlib import Path

from playwright.sync_api import sync_playwright

from core.calculator import calculate_settlement
from core.models import FillVoucherRequest, SettlementDraft
from erp.approval_workflow import save_and_prepare_approval
from erp.voucher_filler import fill_voucher_in_context


def test_prepare_approval_blocks_empty_unbalanced_voucher(tmp_path):
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")
    dummy_pdf = tmp_path / "외근정산서_2026-12-17.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_content(fixture_html, wait_until="load")

        res = save_and_prepare_approval(context, dummy_pdf)
        assert res["success"] is False
        assert res["final_approval_submitted"] is False
        assert res["slip_no"] == ""
        assert "안전 검증 실패" in res["note"]
        browser.close()


def test_save_open_approval_and_attach_pdf_without_final_submit(tmp_path):
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")
    pdf_file = tmp_path / "외근정산서_2026-12-17_증빙통합.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")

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

        # Step 1: Fill voucher + management grid
        req = FillVoucherRequest(
            accounting_date=calc.accounting_date,
            employee_name="김진수",
            project_code="CKS-26-002",
            voucher_lines=calc.voucher_lines,
            fill_management=True,
        )
        fill_res = fill_voucher_in_context(context, req)
        assert fill_res["success"] is True, fill_res

        # Step 2: Save -> verify slip_no -> open 결재상신 -> attach PDF -> STOP before final submit!
        appr_res = save_and_prepare_approval(context, pdf_file)
        assert appr_res["success"] is True, appr_res
        assert appr_res["slip_no"] == "20261217-00099"
        assert appr_res["attached_file"] == pdf_file.name
        assert appr_res["final_approval_submitted"] is False

        # Verify PDF is listed inside approval iframe AND final submit button was NEVER clicked!
        appr_frame = page.frame_locator("#approvalFrame")
        assert pdf_file.name in appr_frame.locator("#akFileUpload344_ul").inner_text()
        appr_frame_obj = next(f for f in page.frames if f.parent_frame and f.frame_element().get_attribute("id") == "approvalFrame")
        assert appr_frame_obj.evaluate("() => window.__FINAL_SUBMIT_CLICKED__") is False

        # Step 2 Resume check: calling again when approval screen is already open MUST NOT re-save!
        voucher_frame_obj = next(f for f in page.frames if f.parent_frame and f.frame_element().get_attribute("id") == "voucherFrame")
        assert voucher_frame_obj.evaluate("() => window.__SAVE_CALL_COUNT__") == 1
        res2 = save_and_prepare_approval(context, pdf_file)
        assert res2["success"] is True
        assert res2["final_approval_submitted"] is False
        assert voucher_frame_obj.evaluate("() => window.__SAVE_CALL_COUNT__") == 1

        browser.close()
