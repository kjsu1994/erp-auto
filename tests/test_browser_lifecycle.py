from __future__ import annotations

import ctypes
import time

from erp.browser_manager import ErpBrowserManager

WM_CLOSE = 0x0010


def _find_visible_hwnds_by_title(substr: str) -> list[int]:
    user32 = ctypes.windll.user32
    hits: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if substr in buf.value:
                    hits.append(int(hwnd))
        return True

    user32.EnumWindows(_cb, 0)
    return hits


def test_wm_close_on_edge_windows_triggers_shutdown_and_releases_browsers():
    mgr = ErpBrowserManager()
    ui_title = "IMT_LIFECYCLE_UI_TEST_771"
    erp_title = "IMT_LIFECYCLE_ERP_TEST_772"

    try:
        def _launch_pair():
            mgr._ensure_browser_unlocked()
            mgr._side_by_side = True
            mgr._erp_page = mgr._context.new_page()
            mgr._erp_page.set_content(f"<html><head><title>{erp_title}</title></head><body>ERP</body></html>")

            mgr._ui_browser = mgr._playwright.chromium.launch(
                channel="msedge",
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )
            mgr._ui_context = mgr._ui_browser.new_context(no_viewport=True)
            mgr._ui_page = mgr._ui_context.new_page()
            mgr._ui_page.set_content(f"<html><head><title>{ui_title}</title></head><body>UI</body></html>")

        mgr.execute(_launch_pair)
        time.sleep(0.5)

        assert mgr.has_browser_closed_after_launch() is False

        # Close right ERP window via real Windows WM_CLOSE (simulating clicking [X])
        erp_hwnds = _find_visible_hwnds_by_title(erp_title)
        assert erp_hwnds, "Expected visible ERP Edge window"
        ctypes.windll.user32.PostMessageW(erp_hwnds[0], WM_CLOSE, 0, 0)
        time.sleep(0.6)

        # Left UI is still open -> app stays alive, and ERP browser MUST be freed promptly!
        deadline = time.time() + 3.0
        while time.time() < deadline:
            assert mgr.has_browser_closed_after_launch() is False
            if mgr._browser is None:
                break
            time.sleep(0.25)
        assert mgr._browser is None

        # Now close left UI window via real Windows WM_CLOSE
        ui_hwnds = _find_visible_hwnds_by_title(ui_title)
        assert ui_hwnds, "Expected visible UI Edge window"
        ctypes.windll.user32.PostMessageW(ui_hwnds[0], WM_CLOSE, 0, 0)

        # Both windows closed -> MUST return True promptly (without hanging on Playwright sync flag!)
        closed_detected = False
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if mgr.has_browser_closed_after_launch():
                closed_detected = True
                break
            time.sleep(0.25)
        assert closed_detected is True
        assert mgr._ui_browser is None
    finally:
        mgr.close()

    assert mgr._playwright is None
    assert mgr._browser is None
    assert mgr._ui_browser is None
    assert mgr._running is False


def test_immediate_erp_reopen_after_wm_close_without_polling_delay():
    """Regression: closing right ERP window and immediately clicking 'ERP 열기' MUST reopen on the 1st click."""
    mgr = ErpBrowserManager()
    erp_title_1 = "IMT_REOPEN_ERP_FIRST_881"
    erp_title_2 = "IMT_REOPEN_ERP_SECOND_882"

    try:
        def _open_first():
            mgr._ensure_browser_unlocked()
            mgr._erp_page = mgr._context.new_page()
            mgr._erp_page.set_content(f"<html><head><title>{erp_title_1}</title></head><body>1</body></html>")
            return id(mgr._browser)

        first_browser_id = mgr.execute(_open_first)
        time.sleep(0.4)

        hwnds = _find_visible_hwnds_by_title(erp_title_1)
        assert hwnds, "Expected visible first ERP Edge window"
        ctypes.windll.user32.PostMessageW(hwnds[0], WM_CLOSE, 0, 0)
        time.sleep(0.25)

        # DO NOT call has_browser_closed_after_launch() first!
        # Immediately call _ensure_browser_unlocked() + _find_erp_page_unlocked(pump=True)
        # exactly as 'ERP 열기' does right after closing the window.
        def _immediate_reopen():
            mgr._ensure_browser_unlocked()
            existing = mgr._find_erp_page_unlocked(pump=True)
            assert existing is None, "Closed ERP page should NOT be returned as alive"
            page2 = mgr._context.new_page()
            mgr._erp_page = page2
            page2.set_content(f"<html><head><title>{erp_title_2}</title></head><body>2</body></html>")
            return id(mgr._browser), mgr._pump_page_alive_unlocked(page2)

        second_browser_id, page2_alive = mgr.execute(_immediate_reopen)
        assert second_browser_id != first_browser_id
        assert page2_alive is True
        time.sleep(0.3)
        assert _find_visible_hwnds_by_title(erp_title_2), "Expected new ERP window immediately on 1st click"
    finally:
        mgr.close()
