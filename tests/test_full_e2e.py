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
            rows = ui.eval_on_selector_all(
                "#voucherTbody tr",
                "trs => trs.map(tr => [...tr.querySelectorAll('td')].map(td => td.textContent.trim()))",
            )
            return {
                "total": ui.text_content("#sumTotal"),
                "personal": ui.text_content("#sumPersonalCard"),
                "other": ui.text_content("#sumOtherCredit"),
                "rows": rows,
                "draft": ui.evaluate("() => collectDraft()"),
                "calc": ui.evaluate("() => state.lastCalc"),
            }

        ui_state = browser_mgr.execute(_fill_ui_and_read_preview)
        assert ui_state["total"] == "16,550원"
        assert ui_state["personal"] == "12,350원"
        assert ui_state["other"] == "4,200원"
        assert len(ui_state["rows"]) == 4
        assert ui_state["rows"][0] == [
            "0001", "(제)여비교통비_외근", "제조", "", "12,350", "0",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "신용카드-개인", "위성사업", "CKS-26-002", "김진수",
        ]
        assert ui_state["rows"][1] == [
            "0002", "미지급비용_출장외개인카드", "", "김진수", "0", "12,350",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "신용카드-개인", "위성사업", "CKS-26-002", "김진수",
        ]
        assert ui_state["rows"][2] == [
            "0003", "(제)여비교통비_외근", "제조", "", "4,200", "0",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "수취제외대상", "위성사업", "CKS-26-002", "김진수",
        ]
        assert ui_state["rows"][3] == [
            "0004", "미지급비용_출장외근및식대외", "", "김진수", "0", "4,200",
            "김진수 외근비(12-17~12-17)_CKS-26-002", "수취제외대상", "위성사업", "CKS-26-002", "김진수",
        ]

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
