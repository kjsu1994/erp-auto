from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

import run as run_mod
from core.version import APP_VERSION, is_newer_version, parse_version_tuple
from erp.voucher_filler import prepare_new_voucher_in_context
from web.server import app

client = TestClient(app)


def test_single_instance_mutex_blocks_second_acquire_and_releases(monkeypatch):
    # Use an isolated mutex name so running app instances on the host never interfere with unit tests
    monkeypatch.setattr(run_mod, "SINGLE_INSTANCE_MUTEX_NAME", "Local\\IMT_ERP_Test_Mutex_991")
    focused = []
    monkeypatch.setattr(run_mod, "_focus_existing_app_window", lambda: focused.append(True) or True)

    ok1, h1 = run_mod._acquire_single_instance_mutex()
    assert ok1 is True and h1
    try:
        ok2, h2 = run_mod._acquire_single_instance_mutex()
        assert ok2 is False and h2 is None
        assert focused == [True]
    finally:
        run_mod._release_single_instance_mutex(h1)

    ok3, h3 = run_mod._acquire_single_instance_mutex()
    assert ok3 is True and h3
    run_mod._release_single_instance_mutex(h3)


def test_version_comparison_and_update_endpoints(monkeypatch):
    assert parse_version_tuple("v1.5.1") == (1, 5, 1)
    assert is_newer_version("v1.5.1", "1.5.0") is True
    assert is_newer_version("v1.5.0", "1.5.0") is False
    assert is_newer_version("v1.4.1", "1.5.0") is False

    import web.server as srv

    monkeypatch.setattr(
        srv,
        "check_github_latest_release",
        lambda timeout_sec=3.0: {
            "current_version": APP_VERSION,
            "latest_version": "9.9.9",
            "update_available": True,
            "release_url": "https://github.com/kjsu1994/erp-auto/releases/tag/v9.9.9",
            "download_url": "https://github.com/kjsu1994/erp-auto/releases/download/v9.9.9/test.exe",
            "asset_name": "test.exe",
            "title": "v9.9.9",
        },
    )
    r = client.get("/api/app/update-check")
    assert r.status_code == 200
    assert r.json()["update_available"] is True

    # Open URL allowlist guard
    r_bad = client.post("/api/app/open-url", json={"url": "https://evil.example.com/x"})
    assert r_bad.status_code == 400

    opened = []
    monkeypatch.setattr(srv.webbrowser, "open", lambda u: opened.append(u) or True)
    r_ok = client.post(
        "/api/app/open-url",
        json={"url": "https://github.com/kjsu1994/erp-auto/releases/tag/v9.9.9"},
    )
    assert r_ok.status_code == 200
    assert opened == ["https://github.com/kjsu1994/erp-auto/releases/tag/v9.9.9"]


def test_prepare_new_voucher_respects_approval_modal_and_clicks_new_on_saved():
    fixture_html = (Path(__file__).resolve().parent / "fixture_systemever.html").read_text(encoding="utf-8")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_content(fixture_html, wait_until="load")
        iframe = page.frames[1]

        # 1) Already blank -> already_blank
        r1 = prepare_new_voucher_in_context(context)
        assert r1["ok"] is True and r1["action"] == "already_blank"

        # 2) Saved slip + approval modal open -> MUST NOT close approval modal or click 신규!
        iframe.evaluate("() => { document.getElementById('txtSlipMstID_txt').value = '20261229-00001'; }")
        page.evaluate("() => { document.getElementById('devDlgArea').style.display = 'block'; }")
        r2 = prepare_new_voucher_in_context(context)
        assert r2["ok"] is True and r2["action"] == "approval_open"
        assert iframe.locator("#txtSlipMstID_txt").input_value() == "20261229-00001"

        # 3) Close approval modal -> now '새 정산' clicks 신규(type=11) and clears saved slip cleanly!
        page.evaluate("() => { document.getElementById('devDlgArea').style.display = 'none'; }")
        r3 = prepare_new_voucher_in_context(context)
        assert r3["ok"] is True and r3["action"] == "clicked_new"
        assert r3["prev_slip_no"] == "20261229-00001"
        assert iframe.locator("#txtSlipMstID_txt").input_value() == ""

        browser.close()
