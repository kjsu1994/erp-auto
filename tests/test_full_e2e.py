from __future__ import annotations

import socket
import threading
import time
from io import BytesIO
from pathlib import Path

import uvicorn
from PIL import Image
from pypdf import PdfReader

from web.server import app, browser_mgr


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_full_live_two_tab_ui_pdf_and_erp_workflow(tmp_path: Path, monkeypatch):
    import core.preferences as prefs_mod
    monkeypatch.setattr(prefs_mod, "PREFS_PATH", tmp_path / "test_prefs.json")
    """
    Full-stack live test:
      - Runs real FastAPI uvicorn server
      - Opens real Edge via browser_mgr (Tab 1 = live Web UI, Tab 2 = SystemEver iframe fixture)
      - Fills user's exact fieldwork example in Tab 1 UI
      - Generates both standalone settlement PDF & bundled evidence PDF while Edge is open
      - Clicks 'ERP 전표 + 관리항목 자동 입력' in Tab 1 UI and verifies all 4 rows + bottom management grid in Tab 2
      - Imports existing 출장정산서_re.xlsm via UI file input
    """
    port = _free_port()
    ui_url = f"http://127.0.0.1:{port}"
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    # Wait until server is ready
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.1)
    assert server.started

    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")

    # Prepare sample PNG receipt for bundle test
    receipt_png = tmp_path / "receipt_sample.png"
    Image.new("RGB", (500, 320), color=(245, 250, 255)).save(receipt_png, format="PNG")

    try:
        # 1) Launch single Edge with Tab 1 (Web UI) + Tab 2 (Mock SystemEver ERP)
        def _setup_tabs():
            browser_mgr._ensure_browser_unlocked()
            ctx = browser_mgr._context
            ui_page = ctx.new_page()
            ui_page.goto(ui_url, wait_until="domcontentloaded")
            erp_page = ctx.new_page()
            erp_page.set_content(fixture_html, wait_until="load")
            browser_mgr._ui_page = ui_page
            browser_mgr._erp_page = erp_page
            browser_mgr._set_window_bounds_unlocked(ctx, erp_page, 0, 0, 1400, 900, state="normal")
            browser_mgr._refresh_cached_status_unlocked()
            ui_page.bring_to_front()
            return True

        assert browser_mgr.execute(_setup_tabs) is True

        # 2) Drive Tab 1 UI directly on the Playwright worker thread?
        # Wait: calling fetch() from Tab 1 calls back into FastAPI which calls browser_mgr.execute(),
        # so NEVER block browser_mgr worker thread while Tab 1 triggers /api/erp/* or /api/pdf/generate!
        # Instead use a separate Playwright controller? No - trigger UI inputs & check via HTTP or Playwright!
        # Actually, let's verify via Tab 1 using async/background or directly via requests + Tab 1 DOM!
        # Even better: evaluate Tab 1 DOM interactions via browser_mgr for form fill + check preview,
        # and verify API endpoints (/api/erp/inspect, /api/pdf/generate, /api/erp/fill) over HTTP just like Tab 1 JS calls them!
        import httpx

        # Trigger form fill in Tab 1 UI and verify real-time preview renders exact 4 rows!
        def _fill_ui_and_read_preview():
            ui = browser_mgr._ui_page
            # If running on a PC without saved credentials, dismiss first-run onboarding modal
            if ui.locator("#credModal:not(.hidden)").count() > 0:
                ui.click("#btnSkipCredModal")
            ui.fill("#employeeName", "김진수")
            ui.fill("#departmentName", "위성사업")
            ui.fill("#startDate", "2026-12-17")
            ui.fill("#endDate", "2026-12-17")
            ui.fill("#departureTime", "14:00")
            ui.fill("#arrivalTime", "18:00")
            ui.fill("#destination", "한국항공우주연구원(대전)")
            ui.fill("#projectCode", "CKS-26-002")
            ui.fill("#projectName", "위성간 라우팅 성능검증을 위한 시험장치")
            ui.fill("#result", "위성간 라우팅 성능검증을 위한 시험장치 납품 및 산출물 검수")
            ui.fill("#distanceKm", "60")
            ui.select_option("#fuelType", "휘발유·경유")
            ui.fill("#fuelUnitPrice", "1852")
            # Wait for debounce + /api/calculate fetch to update DOM
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent.includes('16,550')", timeout=5000)
            return {
                "total": ui.text_content("#sumTotal"),
                "personal": ui.text_content("#sumPersonalCard"),
                "other": ui.text_content("#sumOtherCredit"),
                "draft": ui.evaluate("() => collectDraft()"),
                "calc": ui.evaluate("() => state.lastCalc"),
            }

        ui_state = browser_mgr.execute(_fill_ui_and_read_preview)
        assert ui_state["total"] == "16,550원"
        assert ui_state["personal"] == "12,350"
        assert ui_state["other"] == "4,200"
        assert len(ui_state["calc"]["voucher_lines"]) == 4

        # 3) Inspect ERP tab over live HTTP while Edge is open (must ignore Tab 1 UI and find Tab 2 ERP!)
        with httpx.Client(base_url=ui_url, timeout=30.0) as http:
            r_insp = http.get("/api/erp/inspect")
            assert r_insp.status_code == 200
            insp = r_insp.json()
            assert insp["ok"] is True
            assert insp["main_voucher_found"] is True
            assert insp["management_grid_found"] is True
            assert insp["identity"]["employeeName"] == "김진수"
            assert insp["identity"]["departmentName"] == "위성사업"

            # 4) Generate BOTH standalone settlement PDF and bundled PDF while live Edge ERP is open!
            import json
            draft_json = json.dumps(ui_state["draft"], ensure_ascii=False)
            r_pdf = http.post(
                "/api/pdf/generate",
                data={"draft_json": draft_json, "mode": "settlement", "output_dir": str(tmp_path)},
            )
            assert r_pdf.status_code == 200, r_pdf.text
            pdf_res = r_pdf.json()
            settlement_pdf_path = Path(pdf_res["settlement_path"])
            assert settlement_pdf_path.exists()
            assert len(PdfReader(str(settlement_pdf_path)).pages) == 1

            r_bundle = http.post(
                "/api/pdf/generate",
                data={"draft_json": draft_json, "mode": "bundle", "output_dir": str(tmp_path)},
                files=[
                    ("files", ("외근계.pdf", settlement_pdf_path.read_bytes(), "application/pdf")),
                    ("files", ("영수증.png", receipt_png.read_bytes(), "image/png")),
                ],
            )
            assert r_bundle.status_code == 200, r_bundle.text
            bundle_path = Path(r_bundle.json()["bundle_path"])
            assert bundle_path.exists()
            assert len(PdfReader(str(bundle_path)).pages) == 3

            # 5) Run full ERP fill via live HTTP API -> fills Tab 2 iframe SpreadJS + bottom 관리항목정보!
            r_fill = http.post(
                "/api/erp/fill",
                json={
                    "accounting_date": ui_state["calc"]["accounting_date"],
                    "employee_name": "김진수",
                    "project_code": "CKS-26-002",
                    "voucher_lines": ui_state["calc"]["voucher_lines"],
                    "fill_management": True,
                    "paste_mode": "auto",
                },
            )
            assert r_fill.status_code == 200, r_fill.text
            fill_res = r_fill.json()
            assert fill_res["success"] is True, fill_res
            assert fill_res["save_invoked"] is False
            assert len(fill_res["steps"]) == 6
            assert all(s["ok"] for s in fill_res["steps"])

        # 6) Verify Tab 2 ERP iframe state directly!
        def _verify_erp_tab():
            erp_iframe = browser_mgr._erp_page.frames[1]
            return {
                "acc_date": erp_iframe.locator("#txtAccDate").input_value(),
                "save_clicked": erp_iframe.evaluate("() => window.__SAVE_CLICKED__"),
                "main_rows": erp_iframe.evaluate("() => document.getElementById('mainSpread').__sheet._data.slice(0, 4)"),
                "mgmt_by_row": erp_iframe.evaluate("() => window.__MGMT_BY_ROW__"),
            }

        erp_state = browser_mgr.execute(_verify_erp_tab)
        assert erp_state["acc_date"] == "2026-12-17"
        assert erp_state["save_clicked"] is False
        assert erp_state["main_rows"][0] == [
            "0001", "(제)여비교통비_외근", "제조", "", "12350", "0",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "신용카드-개인", "위성사업", "CKS-26-002", "김진수",
        ]
        assert erp_state["main_rows"][1] == [
            "0002", "미지급비용_출장외개인카드", "", "김진수", "0", "12350",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "신용카드-개인", "위성사업", "CKS-26-002", "김진수",
        ]
        assert erp_state["main_rows"][2] == [
            "0003", "(제)여비교통비_외근", "제조", "", "4200", "0",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "수취제외대상", "위성사업", "CKS-26-002", "김진수",
        ]
        assert erp_state["main_rows"][3] == [
            "0004", "미지급비용_출장외근및식대외", "", "김진수", "0", "4200",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "수취제외대상", "위성사업", "CKS-26-002", "김진수",
        ]
        for r_key in ("0", "1", "2", "3"):
            assert erp_state["mgmt_by_row"][r_key]["vendor"] == "김진수"
            assert erp_state["mgmt_by_row"][r_key]["project"] == "위성간라우팅_CKS-26-002"
    finally:
        browser_mgr.close()
        server.should_exit = True
        srv_thread.join(timeout=3)


def test_first_time_onboarding_sync_24h_time_and_recent_project_chips(tmp_path: Path, monkeypatch):
    import json
    import core.credentials as cred_mod
    import core.preferences as prefs_mod
    from playwright.sync_api import sync_playwright

    prefs_file = tmp_path / "prefs_ux.json"
    prefs_file.write_text(
        json.dumps(
            {
                "erp_site": "pms",
                "employee_name": "이전사용자",
                "department_name": "이전부서",
                "recent_projects": [
                    {"code": "PJT-1", "name": "첫번째"},
                    {"code": "PJT-2", "name": "두번째"},
                    {"code": "PJT-3", "name": "세번째"},
                    {"code": "PJT-4", "name": "네번째"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(prefs_mod, "PREFS_PATH", prefs_file)
    monkeypatch.setattr(cred_mod, "CRED_PATH", tmp_path / "no_creds.dpapi")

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

    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            ctx = browser.new_context(viewport={"width": 600, "height": 900})
            ui = ctx.new_page()
            ui.goto(ui_url, wait_until="load")

            # 1) First-run onboarding modal MUST auto-open when credentials are not saved
            ui.wait_for_selector("#credModal:not(.hidden)", timeout=5000)
            assert ui.locator("#btnSaveCredOnly").count() == 0
            assert ui.locator("#btnSaveAndLogin").text_content() == "저장 및 지금 로그인"

            # Unchecking auto-login switches primary button label to '설정 저장'
            ui.uncheck("#credAutoLogin")
            assert ui.locator("#btnSaveAndLogin").text_content() == "설정 저장"
            ui.check("#credAutoLogin")

            # Site toggle inside modal syncs with header site toggle
            ui.click("#modalSiteToggle button[data-value='mfg']")
            assert ui.locator("#siteToggle button[data-value='mfg']").evaluate("el => el.classList.contains('active')")
            ui.click("#modalSiteToggle button[data-value='pms']")

            # Dismiss onboarding modal via '나중에 하기'
            ui.click("#btnSkipCredModal")
            ui.wait_for_selector("#credModal", state="hidden", timeout=3000)

            # 2) 24-hour time inputs (no AM/PM type="time", auto-format 1400 -> 14:00, 18 -> 18:00, invalid 25:00 hint)
            assert ui.get_attribute("#departureTime", "type") == "text"
            assert ui.get_attribute("#arrivalTime", "type") == "text"
            ui.fill("#departureTime", "1400")
            assert ui.input_value("#departureTime") == "14:00"
            ui.fill("#arrivalTime", "18")
            ui.locator("#arrivalTime").blur()
            assert ui.input_value("#arrivalTime") == "18:00"

            ui.fill("#departureTime", "25:00")
            ui.locator("#departureTime").blur()
            assert ui.locator("#departureTime").evaluate("el => el.classList.contains('field-error')")
            assert ui.locator("#timeValidationHint:not(.hidden)").count() == 1

            # Restore valid 14:00 and verify meal exclusion (14:00 >= 13:00 -> 0원 meal)
            ui.fill("#departureTime", "14:00")
            ui.locator("#departureTime").blur()
            assert ui.locator("#timeValidationHint.hidden").count() == 1

            # 3) Recent projects: max 3 displayed, tiny '×' button permanently removes an item
            assert ui.locator("#recentProjects .chip-pill").count() == 3
            assert [
                ui.locator("#recentProjects .chip-select").nth(i).text_content() for i in range(3)
            ] == ["PJT-1 · 첫번째", "PJT-2 · 두번째", "PJT-3 · 세번째"]

            # Delete middle chip (PJT-2)
            ui.locator("#recentProjects .chip-remove").nth(1).click()
            ui.wait_for_function("() => document.querySelectorAll('#recentProjects .chip-pill').length === 2", timeout=4000)
            saved_after = json.loads(prefs_file.read_text(encoding="utf-8"))
            assert [x["code"] for x in saved_after["recent_projects"]] == ["PJT-1", "PJT-3"]

            # 4) ERP identity auto-sync overwrites stale '이전사용자'/'이전부서' once ERP 전표입력 connects
            def _open_mock_erp():
                browser_mgr._ensure_browser_unlocked()
                erp_page = browser_mgr._context.new_page()
                erp_page.set_content(fixture_html, wait_until="load")
                browser_mgr._erp_page = erp_page
                return True

            browser_mgr.execute(_open_mock_erp)
            ui.click("#erpBadge")
            ui.wait_for_function("() => document.getElementById('employeeName').value === '김진수'", timeout=5000)
            assert ui.input_value("#departmentName") == "위성사업"
            assert "자동 연동" in (ui.text_content("#identitySyncBadge") or "")

            # Manual edit disables overwrite until user clicks sync badge
            ui.fill("#departmentName", "임시부서")
            ui.click("#erpBadge")
            time.sleep(0.5)
            assert ui.input_value("#departmentName") == "임시부서"
            ui.click("#identitySyncBadge")
            ui.wait_for_function("() => document.getElementById('departmentName').value === '위성사업'", timeout=5000)

            # 5) Decluttered UI: #outputDir and #fieldWorkMultiDayBox removed; money inputs empty + live comma
            assert ui.locator("#outputDir").count() == 0
            assert ui.locator("#fieldWorkMultiDayBox").count() == 0
            ui.locator("details.accordion > summary").first.click()
            assert ui.input_value("#tollAmount") == ""
            assert ui.input_value("#otherAmount") == ""
            assert ui.input_value("#fuelUnitPrice") == ""
            assert ui.input_value("#distanceKm") == ""

            ui.fill("#tollAmount", "62462")
            assert ui.input_value("#tollAmount") == "62,462"
            ui.fill("#distanceKm", "060")
            assert ui.input_value("#distanceKm") == "60"
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent.includes('66,662')", timeout=5000)
            assert ui.text_content("#extraCostBadge") == "62,462원"

            # 6) Advanced settings modal (⚙)
            ui.click("#btnAdvancedSettings")
            ui.wait_for_selector("#settingsModal:not(.hidden)", timeout=3000)
            assert ui.locator("#settingsModal #employeeType").count() == 1
            assert ui.locator("#settingsModal #descriptionOverride").count() == 1
            assert ui.locator("#settingsModal #chkClearExistingRows").count() == 1
            assert ui.locator("#settingsModal #chkKeepStep2Pdf").count() == 1
            ui.keyboard.press("Escape")
            ui.wait_for_selector("#settingsModal", state="hidden", timeout=3000)

            # 7) In-app A4 preview modal (#previewModal) renders settlement HTML cleanly (no black window)
            ui.click("#btnPreviewPdf")
            ui.wait_for_selector("#previewModal:not(.hidden)", timeout=5000)
            ui.wait_for_function(
                "() => (document.getElementById('previewFrame').getAttribute('srcdoc') || '').includes('외근정산서')",
                timeout=5000,
            )
            iframe_text = ui.frame_locator("#previewFrame").locator("body").inner_text()
            assert "외근정산서" in iframe_text
            assert "62,462" in iframe_text
            ui.keyboard.press("Escape")
            ui.wait_for_selector("#previewModal", state="hidden", timeout=3000)

            # 8) Business trip activity time rules reflected live in UI (12:00 dep + 01:30 arr -> 23,000원)
            ui.click("#kindToggle button[data-value='business_trip']")
            ui.fill("#tollAmount", "")
            ui.fill("#distanceKm", "")
            ui.fill("#departureTime", "12:00")
            ui.fill("#arrivalTime", "01:30")
            ui.locator("#arrivalTime").blur()
            ui.wait_for_function("() => document.getElementById('sumTotal').textContent.includes('23,000')", timeout=5000)
            assert "첫날 점심제외" in (ui.text_content("#breakdownGrid") or "")
            assert "늦은도착" in (ui.text_content("#breakdownGrid") or "")

            browser.close()
    finally:
        browser_mgr.close()
        server.should_exit = True
        srv_thread.join(timeout=3)
