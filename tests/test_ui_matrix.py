from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

from web.server import app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_comprehensive_all_fields_matrix_and_edge_cases(tmp_path: Path, monkeypatch):
    """
    Exercises every single UI input field across fieldwork & business trip combinations:
      - Fieldwork: morning/afternoon/overnight return, decimal distance, all 3 fuel types,
        live comma formatting on toll/other/fuel/transit(3 rows), A4 preview modal
      - Business trip: noon lunch exclusion, early departure (+5,000), late arrival (+5,000),
        multi-day accommodation (서울·경기, 기타지역, 도서·특수지역 실비)
      - Advanced settings modal (⚙): employeeType, descriptionOverride, includeZeroPairs,
        accountClassMode (자동/판관/제조), ERP site toggle (pms vs mfg cost center)
      - Reset ('새 정산') clears all inputs cleanly with no stale zeros or NaN
    """
    import core.preferences as prefs_mod
    import web.server as srv

    prefs_file = tmp_path / "matrix_prefs.json"
    prefs_file.write_text(
        json.dumps({"erp_site": "pms", "employee_name": "김진수", "department_name": "위성사업"}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(prefs_mod, "PREFS_PATH", prefs_file)
    monkeypatch.setattr(srv, "get_credential_status", lambda: {"saved": True, "user_id": "t@imtplus.com", "auto_login": True})

    port = _free_port()
    ui_url = f"http://127.0.0.1:{port}"
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.1)
    assert server.started

    page_errors: list[str] = []
    console_errors: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            ctx = browser.new_context(viewport={"width": 620, "height": 950})
            ui = ctx.new_page()
            ui.on("pageerror", lambda err: page_errors.append(str(err)))
            ui.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            ui.goto(ui_url, wait_until="load")
            ui.wait_for_function("() => document.getElementById('employeeName').value === '김진수'", timeout=5000)

            # 0) Verify removed elements & clean empty numeric placeholders
            assert ui.locator("#outputDir").count() == 0
            assert ui.locator("#fieldWorkMultiDayBox").count() == 0
            assert ui.input_value("#distanceKm") == ""
            assert ui.input_value("#fuelUnitPrice") == ""
            ui.locator("details.accordion > summary").first.click()
            assert ui.input_value("#tollAmount") == ""
            assert ui.input_value("#otherAmount") == ""

            # 1) FIELDWORK FULL CASE: decimal distance + gasoline + toll + other + 3 transits + morning departure
            ui.fill("#startDate", "2026-12-24")
            ui.dispatch_event("#startDate", "change")
            assert ui.input_value("#endDate") == "2026-12-24"
            ui.fill("#departureTime", "0900")
            ui.fill("#arrivalTime", "1800")
            ui.fill("#destination", "한국항공우주연구원(대전)")
            ui.fill("#projectCode", "CKS-26-002")
            ui.fill("#projectName", "위성간 라우팅 시험장치")
            ui.fill("#result", "시험장치 납품 및 검수")

            ui.fill("#distanceKm", "060.5")
            assert ui.input_value("#distanceKm") == "60.5"
            ui.select_option("#fuelType", "휘발유·경유")
            ui.fill("#fuelUnitPrice", "1852")
            assert ui.input_value("#fuelUnitPrice") == "1,852"

            ui.fill("#tollAmount", "62462")
            assert ui.input_value("#tollAmount") == "62,462"
            ui.fill("#tollDetail", "고속도로 통행료")
            ui.fill("#otherAmount", "5500")
            assert ui.input_value("#otherAmount") == "5,500"
            ui.fill("#otherDetail", "주차비")

            transit_modes = ui.locator(".transit-mode")
            transit_amounts = ui.locator(".transit-amount")
            transit_modes.nth(0).select_option("고속버스")
            transit_amounts.nth(0).fill("12300")
            assert transit_amounts.nth(0).input_value() == "12,300"
            transit_modes.nth(1).select_option("택시")
            transit_amounts.nth(1).fill("8500")
            assert transit_amounts.nth(1).input_value() == "8,500"
            transit_modes.nth(2).select_option("기차")
            transit_amounts.nth(2).fill("24000")
            assert transit_amounts.nth(2).input_value() == "24,000"

            # Expected:
            # fuel = ROUNDUP(60.5 / 9 * 1852, -1) = ROUNDUP(12449.55..., -1) = 12,450
            # depr = ROUND(60.5 * 70) = 4,235
            # meal = 12,000 (09:00 < 13:00)
            # toll(62,462) + other(5,500) + transit(12,300+8,500+24,000=44,800) = 112,762
            # personal_card = 12,450 + 112,762 = 125,212
            # other_credit = 12,000 + 4,235 = 16,235
            # total = 141,447
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '141,447원'", timeout=5000)
            assert ui.text_content("#sumPersonalCard") == "125,212"
            assert ui.text_content("#sumOtherCredit") == "16,235"
            assert ui.text_content("#extraCostBadge") == "112,762원"

            # Check A4 preview modal renders ALL items cleanly (no black screen)
            ui.click("#btnPreviewPdf")
            ui.wait_for_selector("#previewModal:not(.hidden)", timeout=5000)
            ui.wait_for_function(
                "() => (document.getElementById('previewFrame').getAttribute('srcdoc') || '').includes('141,447')",
                timeout=5000,
            )
            fw_preview_text = ui.frame_locator("#previewFrame").locator("body").inner_text()
            assert "외근정산서" in fw_preview_text
            assert "141,447" in fw_preview_text
            assert "고속버스 12,300원" in fw_preview_text
            ui.keyboard.press("Escape")
            ui.wait_for_selector("#previewModal", state="hidden", timeout=3000)

            # 2) Fuel types: 가스(7) and 전기(5)
            ui.select_option("#fuelType", "가스")
            # fuel = ROUNDUP(60.5 / 7 * 1852, -1) = ROUNDUP(16006.57..., -1) = 16,010 -> diff +3,560 -> 145,007
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '145,007원'", timeout=5000)
            ui.select_option("#fuelType", "전기")
            # fuel = ROUNDUP(60.5 / 5 * 1852, -1) = ROUNDUP(22409.2, -1) = 22,410 -> diff +6,400 -> 151,407
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '151,407원'", timeout=5000)

            # 3) Fieldwork overnight return: manual endDate = next day, dep=14:00, arr=01:30 -> meal MUST be 0 (not 12,000!)
            ui.fill("#distanceKm", "")
            ui.fill("#fuelUnitPrice", "")
            ui.fill("#tollAmount", "")
            ui.fill("#otherAmount", "")
            for i in range(3):
                transit_amounts.nth(i).fill("")
            ui.fill("#endDate", "2026-12-25")
            ui.dispatch_event("#endDate", "change")
            ui.fill("#departureTime", "14:00")
            ui.fill("#arrivalTime", "01:30")
            ui.locator("#arrivalTime").blur()
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '0원'", timeout=5000)
            # Morning departure + overnight return -> 1 day meal (12,000원), NOT 2 days (24,000원)!
            ui.fill("#departureTime", "09:00")
            ui.locator("#departureTime").blur()
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '12,000원'", timeout=5000)

            # 4) BUSINESS TRIP: multi-day 3박 4일 + early dep (06:30) + late arr (00:45) + all 3 accommodation regions
            ui.click("#kindToggle button[data-value='business_trip']")
            ui.fill("#startDate", "2026-12-20")
            ui.dispatch_event("#startDate", "change")
            ui.fill("#endDate", "2026-12-23")
            ui.dispatch_event("#endDate", "change")
            ui.fill("#departureTime", "06:30")
            ui.fill("#arrivalTime", "00:45")
            ui.locator("#arrivalTime").blur()
            # 4 days, 3 nights:
            # activity = 30,000*4 + 3*5,000(연속) + 5,000(이른출발) + 5,000(늦은도착) = 145,000
            # 서울·경기: 3 * 70,000 = 210,000 -> total = 355,000
            ui.select_option("#accommodationRegion", "서울·경기")
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '355,000원'", timeout=5000)
            breakdown = ui.text_content("#breakdownGrid") or ""
            assert "이른출발" in breakdown and "늦은도착" in breakdown

            # 기타지역: 3 * 60,000 = 180,000 -> total = 325,000
            ui.select_option("#accommodationRegion", "기타지역")
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '325,000원'", timeout=5000)

            # 도서·특수지역 실비: 145,000 -> total = 290,000
            ui.select_option("#accommodationRegion", "도서·특수지역")
            ui.fill("#specialAccommodationCost", "145000")
            assert ui.input_value("#specialAccommodationCost") == "145,000"
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '290,000원'", timeout=5000)

            # Business trip preview modal check
            ui.click("#btnPreviewPdf")
            ui.wait_for_selector("#previewModal:not(.hidden)", timeout=5000)
            ui.wait_for_function(
                "() => (document.getElementById('previewFrame').getAttribute('srcdoc') || '').includes('출장정산서')",
                timeout=5000,
            )
            trip_preview_text = ui.frame_locator("#previewFrame").locator("body").inner_text()
            assert "출장정산서" in trip_preview_text
            assert "290,000" in trip_preview_text
            ui.keyboard.press("Escape")
            ui.wait_for_selector("#previewModal", state="hidden", timeout=3000)

            # 5) Advanced settings modal (⚙): employeeType, descriptionOverride, includeZeroPairs, accountClassMode, mfg site
            ui.click("#btnAdvancedSettings")
            ui.wait_for_selector("#settingsModal:not(.hidden)", timeout=3000)
            # 재택근무자 -> lunch(12,000) excluded every day -> activity drops by 4 * 12,000 = 48,000 -> 242,000
            ui.select_option("#employeeType", "재택근무자")
            ui.fill("#descriptionOverride", "커스텀 적요 테스트")
            ui.check("#includeZeroPairs")
            ui.click("#btnCloseSettingsModal")
            ui.wait_for_selector("#settingsModal", state="hidden", timeout=3000)
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent === '242,000원'", timeout=5000)

            calc_state = ui.evaluate("() => state.lastCalc")
            assert calc_state["description"] == "커스텀 적요 테스트"
            assert len(calc_state["voucher_lines"]) == 4  # includeZeroPairs=True keeps 0-won card pair

            # Account class mode 판관 + ERP site mfg (cost center = department_name)
            ui.select_option("#accountClassMode", "pan")
            ui.click("#siteToggle button[data-value='mfg']")
            ui.wait_for_function(
                "() => state.lastCalc && state.lastCalc.account_class === '판' && state.lastCalc.voucher_lines[0].cost_center === '위성사업'",
                timeout=5000,
            )

            # 6) Reset ('새 정산') clears all inputs cleanly without zeros or errors
            ui.click("#btnResetDraft")
            ui.wait_for_function("() => document.getElementById('tollAmount').value === '' && document.getElementById('destination').value === ''", timeout=5000)
            assert ui.input_value("#distanceKm") == ""
            assert ui.input_value("#specialAccommodationCost") == ""
            assert ui.input_value("#descriptionOverride") == ""

            # 7) UX: Developer step logs (#erpStepList / #erpLog) removed; humanizeError translates all technical errors
            assert ui.locator("#erpStepList").count() == 0
            assert ui.locator("#erpLog").count() == 0
            error_checks = ui.evaluate(
                """() => {
                    const cases = [
                        ["TypeError: Failed to fetch", null],
                        ["Target page, context or browser has been closed", "open_erp"],
                        ["Page.click: Timeout 30000ms exceeded", "open_erp"],
                        ["이미 저장된 전표(전표번호 20261229-0001)가 열려 있어 중단합니다.", "new_voucher"],
                        ["PermissionError: [WinError 32] 다른 프로세스가 파일을 사용 중", null],
                        ["pypdf.errors.PdfReadError: File has not been decrypted", null],
                        ["TypeError: Cannot read properties of null (reading 'foo')", null],
                    ];
                    return cases.map(([raw, expectedAction]) => {
                        const res = humanizeError(raw);
                        return {
                            raw,
                            expectedAction,
                            title: res.title,
                            body: res.body,
                            quickAction: res.quickAction,
                            techDetail: res.techDetail,
                        };
                    });
                }"""
            )
            for item in error_checks:
                assert item["quickAction"] == item["expectedAction"], item
                assert "Failed to fetch" not in item["body"]
                assert "Target page" not in item["body"]
                assert "Timeout" not in item["body"]
                assert "TypeError" not in item["body"]
                assert "PermissionError" not in item["body"]
                assert item["techDetail"] == item["raw"]

            # Render humanized alert card and verify collapsed tech details + one-click action button
            ui.evaluate(
                """() => {
                    const f = humanizeError("Target page, context or browser has been closed");
                    showErpAlert(f.title, f.body, [], [], { quickAction: f.quickAction, techDetail: f.techDetail });
                }"""
            )
            ui.wait_for_selector("#erpAlertBox:not(.hidden)", timeout=3000)
            assert ui.text_content("#erpAlertTitle") == "ERP 창이 닫혀 있습니다"
            assert ui.text_content("#btnAlertQuickAction") == "ERP 열기"
            assert ui.locator("#erpAlertTechDetails").evaluate("el => !el.classList.contains('hidden') && el.open === false")
            assert ui.text_content("#erpAlertTechText") == "Target page, context or browser has been closed"

            # 8) Zero JS runtime or console errors throughout the entire matrix!
            assert page_errors == [], f"JS page errors detected: {page_errors}"
            assert console_errors == [], f"Browser console errors detected: {console_errors}"

            browser.close()
    finally:
        server.should_exit = True
        srv_thread.join(timeout=3)
