from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import logging
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")

ERP_URLS = {
    "pms": "https://pms.systemevererp.com/",
    "mfg": "https://mfg.systemevererp.com/",
}


def get_primary_work_area() -> tuple[int, int, int, int]:
    """Return primary monitor work area (left, top, width, height) excluding Windows taskbar."""
    try:
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
            w = max(800, int(rect.right - rect.left))
            h = max(600, int(rect.bottom - rect.top))
            return int(rect.left), int(rect.top), w, h
    except Exception:
        pass
    return 0, 0, 1920, 1032


def compute_side_by_side_bounds(work_area: tuple[int, int, int, int]) -> dict[str, Any]:
    avail_l, avail_t, avail_w, avail_h = work_area
    left_w = max(500, min(520, int(avail_w * 0.27)))
    right_w = max(860, avail_w - left_w)
    return {
        "avail_l": avail_l,
        "avail_t": avail_t,
        "avail_w": avail_w,
        "avail_h": avail_h,
        "left_w": left_w,
        "right_w": right_w,
    }


def _is_ui_url(url: str) -> bool:
    low = (url or "").lower()
    return low.startswith("http://127.0.0.1:") or low.startswith("http://localhost:")


class ErpBrowserManager:
    """
    Manages two Edge windows side-by-side on wide displays (>= 1360 DIP):
      - Left window (~500px): Compact Settlement UI panel
      - Right window (remaining width): Real SystemEver ERP browser
    Falls back to a single maximized 2-tab window on small screens (< 1360 DIP).
    All Playwright calls run on one dedicated worker thread.
    """

    def __init__(self) -> None:
        self._tasks: queue.Queue[tuple[Callable[[], Any], queue.Queue[tuple[bool, Any]]]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._playwright = None

        # ERP browser/context (right window, or shared window in small-screen fallback)
        self._browser = None
        self._context = None
        self._erp_page = None

        # Dedicated UI browser/context (left window in Edge fallback mode)
        self._ui_browser = None
        self._ui_context = None
        self._ui_page = None

        # Native pywebview (WebView2) left UI window when launched via run.py desktop mode
        self._native_ui_window = None
        self._preview_window = None
        self._native_work_area: tuple[int, int, int, int] | None = None

        self._side_by_side = False
        self._running = False
        self._launched_once = False
        self._lock = threading.Lock()
        self._cached_status: dict[str, Any] = {"open": False, "url": "", "page_count": 0}

    def attach_native_ui_window(self, window, work_area: tuple[int, int, int, int]) -> None:
        self._native_ui_window = window
        self._native_work_area = work_area
        self._side_by_side = work_area[2] >= 1360

        def _on_main_closed() -> None:
            pv = self._preview_window
            self._preview_window = None
            if pv is not None:
                try:
                    pv.destroy()
                except Exception:
                    pass

        try:
            window.events.closed += _on_main_closed
        except Exception:
            pass

    def detach_native_ui_window(self) -> None:
        self._native_ui_window = None
        pv = self._preview_window
        self._preview_window = None
        if pv is not None:
            try:
                pv.destroy()
            except Exception:
                pass

    def open_native_preview_url(self, url: str, title: str = "정산서 양식 미리보기") -> bool:
        """
        Open a full-size (~860x940) standalone native pywebview popup window pointing to a local HTTP URL.
        Using url= (instead of html= / NavigateToString) avoids the WinForms WebView2 black-screen bug.
        """
        if self._native_ui_window is None:
            return False
        # Reuse existing preview popup if still open
        if self._preview_window is not None:
            try:
                self._preview_window.load_url(url)
                return True
            except Exception:
                self._preview_window = None
        try:
            import webview

            work_area = self._native_work_area or get_primary_work_area()
            avail_l, avail_t, avail_w, avail_h = work_area
            pop_w = min(860, max(760, avail_w - 80))
            pop_h = min(960, max(700, avail_h - 60))
            pop_x = avail_l + max(20, (avail_w - pop_w) // 2)
            pop_y = avail_t + max(20, (avail_h - pop_h) // 2)

            win = webview.create_window(
                title,
                url=url,
                width=pop_w,
                height=pop_h,
                x=pop_x,
                y=pop_y,
                resizable=True,
                background_color="#ffffff",
            )
            self._preview_window = win

            def _on_closed() -> None:
                if self._preview_window is win:
                    self._preview_window = None

            try:
                win.events.closed += _on_closed
            except Exception:
                pass
            return True
        except Exception as exc:
            logging.warning("Native preview popup failed: %s", exc)
            return False

    def prompt_save_pdf_path(self, default_dir: Path, default_filename: str) -> tuple[bool, Path | None]:
        """
        Show native Windows '다른 이름으로 저장' dialog owned by the left pywebview window.
        Returns (dialog_shown, chosen_path_or_None_if_cancelled).
        """
        if self._native_ui_window is None:
            return False, None
        try:
            import webview

            dialog_type = getattr(getattr(webview, "FileDialog", None), "SAVE", 30)
            init_dir = str(default_dir) if default_dir and default_dir.exists() else ""
            res = self._native_ui_window.create_file_dialog(
                dialog_type,
                directory=init_dir,
                save_filename=default_filename,
                file_types=("PDF 파일 (*.pdf)",),
            )
            if not res:
                return True, None
            chosen_raw = res[0] if isinstance(res, (list, tuple)) else str(res)
            chosen_raw = str(chosen_raw or "").strip()
            if not chosen_raw:
                return True, None
            chosen = Path(chosen_raw)
            if chosen.suffix.lower() != ".pdf":
                chosen = chosen.with_suffix(".pdf")
            return True, chosen
        except Exception:
            logging.exception("Native SaveFileDialog failed; falling back to automatic output directory")
            return False, None

    def cleanup_closed_erp_if_needed(self) -> bool:
        """Pump ERP browser state and immediately release dead msedge.exe memory if user closed only the ERP window."""
        if not self._launched_once or not self._running:
            return False
        try:
            def _check() -> bool:
                alive = self._is_alive_unlocked(pump=True)
                self._refresh_cached_status_unlocked()
                return not alive

            return self.execute(_check)
        except Exception:
            return False

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._running = True
            self._thread = threading.Thread(target=self._worker_loop, name="PlaywrightErpWorker", daemon=True)
            self._thread.start()

    def _worker_loop(self) -> None:
        while self._running:
            fn, resp_q = self._tasks.get()
            try:
                result = fn()
                resp_q.put((True, result))
            except Exception as exc:
                resp_q.put((False, exc))

    def execute(self, fn: Callable[[], T]) -> T:
        self._ensure_thread()
        resp_q: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)
        self._tasks.put((fn, resp_q))
        ok, payload = resp_q.get()
        if ok:
            return payload
        raise payload

    def _close_erp_browser_unlocked(self) -> None:
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
        if not self._side_by_side:
            self._ui_context = None
            self._ui_page = None
        self._context = None
        self._browser = None
        self._erp_page = None

    def _close_ui_browser_unlocked(self) -> None:
        if self._side_by_side:
            if self._ui_context is not None:
                try:
                    self._ui_context.close()
                except Exception:
                    pass
            if self._ui_browser is not None:
                try:
                    self._ui_browser.close()
                except Exception:
                    pass
        self._ui_context = None
        self._ui_browser = None
        self._ui_page = None

    def _pump_page_alive_unlocked(self, page) -> bool:
        """
        Actively pump Playwright's sync greenlet/driver pipe via a 1ms wait_for_timeout IPC call.
        Without an IPC call, Playwright sync's page.is_closed() stays False even after
        the user closes the Edge window (WM_CLOSE), leaving --no-startup-window msedge.exe
        processes alive in memory indefinitely.
        Using wait_for_timeout(1) instead of evaluate() avoids blocking on page navigation or JS dialogs.
        """
        if page is None:
            return False
        try:
            if page.is_closed():
                return False
            page.wait_for_timeout(1)
            return not page.is_closed()
        except Exception:
            return False

    def _is_alive_unlocked(self, pump: bool = False) -> bool:
        if self._browser is None or self._context is None:
            return False
        try:
            if not self._browser.is_connected():
                raise RuntimeError("disconnected")
            if pump:
                alive_pages = []
                for p in list(self._context.pages):
                    if self._pump_page_alive_unlocked(p):
                        alive_pages.append(p)
                if not alive_pages:
                    # All pages/windows closed: close --no-startup-window msedge.exe immediately to free RAM
                    self._close_erp_browser_unlocked()
                    return False
                if self._erp_page is not None and self._erp_page not in alive_pages:
                    self._erp_page = None
            else:
                _ = self._context.pages
            return True
        except Exception:
            self._close_erp_browser_unlocked()
            return False

    def _is_ui_alive_unlocked(self, pump: bool = False) -> bool:
        if self._native_ui_window is not None:
            return True
        if self._ui_page is None:
            return False
        try:
            if self._ui_browser is not None and not self._ui_browser.is_connected():
                self._close_ui_browser_unlocked()
                return False
            if pump:
                alive = self._pump_page_alive_unlocked(self._ui_page)
                if not alive:
                    # Also check if another UI tab exists in _ui_context before declaring closed
                    if self._side_by_side and self._ui_context is not None:
                        for p in list(self._ui_context.pages):
                            if self._pump_page_alive_unlocked(p):
                                self._ui_page = p
                                return True
                        self._close_ui_browser_unlocked()
                    else:
                        self._ui_page = None
                    return False
                return True
            return not self._ui_page.is_closed()
        except Exception:
            if self._side_by_side:
                self._close_ui_browser_unlocked()
            else:
                self._ui_page = None
            return False

    def _refresh_cached_status_unlocked(self) -> None:
        if not self._is_alive_unlocked():
            self._cached_status = {"open": False, "url": "", "page_count": 0}
            return
        erp_page = self._find_erp_page_unlocked()
        self._cached_status = {
            "open": erp_page is not None,
            "url": erp_page.url if erp_page else "",
            "page_count": len(self._context.pages),
        }

    def _ensure_browser_unlocked(self) -> None:
        from playwright.sync_api import sync_playwright

        if self._playwright is None:
            self._playwright = sync_playwright().start()

        if not self._is_alive_unlocked(pump=True):
            self._browser = self._playwright.chromium.launch(
                channel="msedge",
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )
            self._context = self._browser.new_context(no_viewport=True)
            self._launched_once = True
            self._erp_page = None

    def _find_erp_page_unlocked(self, pump: bool = False):
        if self._erp_page is not None:
            alive = self._pump_page_alive_unlocked(self._erp_page) if pump else (not self._erp_page.is_closed())
            if alive:
                return self._erp_page
            self._erp_page = None
        if self._context is None:
            return None
        for page in list(self._context.pages):
            alive = self._pump_page_alive_unlocked(page) if pump else (not page.is_closed())
            if alive and not _is_ui_url(page.url):
                self._erp_page = page
                return page
        return None

    def _set_window_bounds_unlocked(self, context, page, left: int, top: int, width: int, height: int, state: str = "normal") -> None:
        try:
            cdp = context.new_cdp_session(page)
            win = cdp.send("Browser.getWindowForTarget")
            bounds: dict[str, Any] = {"windowState": state}
            if state == "normal":
                bounds.update({"left": int(left), "top": int(top), "width": int(width), "height": int(height)})
            cdp.send("Browser.setWindowBounds", {"windowId": win["windowId"], "bounds": bounds})
        except Exception:
            pass

    def _arrange_windows_unlocked(self) -> dict[str, Any]:
        erp_alive = self._is_alive_unlocked(pump=True)
        erp_page = self._find_erp_page_unlocked() if erp_alive else None

        # Native pywebview left UI window + Right Edge ERP window
        if self._native_ui_window is not None:
            work_area = self._native_work_area or get_primary_work_area()
            b = compute_side_by_side_bounds(work_area)
            avail_l, avail_t, avail_w, avail_h = b["avail_l"], b["avail_t"], b["avail_w"], b["avail_h"]
            left_w, right_w = b["left_w"], b["right_w"]
            try:
                self._native_ui_window.move(avail_l, avail_t)
                self._native_ui_window.resize(left_w, avail_h)
            except Exception:
                pass
            if erp_page is not None:
                if avail_w >= 1360:
                    self._set_window_bounds_unlocked(
                        self._context, erp_page, avail_l + left_w, avail_t, right_w, avail_h, state="normal"
                    )
                else:
                    self._set_window_bounds_unlocked(self._context, erp_page, 0, 0, 0, 0, state="maximized")
                try:
                    erp_page.bring_to_front()
                except Exception:
                    pass
            return {
                "ok": True,
                "mode": "native_side_by_side" if avail_w >= 1360 else "native_overlap",
                "left_width": left_w,
                "right_width": right_w,
                "height": avail_h,
            }

        if not erp_alive:
            return {"ok": False, "mode": "none"}
        if not self._side_by_side or not self._is_ui_alive_unlocked() or erp_page is None:
            ref_page = self._ui_page if self._is_ui_alive_unlocked() else erp_page
            if ref_page is not None:
                self._set_window_bounds_unlocked(self._context, ref_page, 0, 0, 0, 0, state="maximized")
            return {"ok": True, "mode": "tabs"}

        avail = self._ui_page.evaluate(
            "() => ({ l: screen.availLeft || 0, t: screen.availTop || 0, w: screen.availWidth, h: screen.availHeight })"
        )
        avail_l = int(avail["l"])
        avail_t = int(avail["t"])
        avail_w = int(avail["w"])
        avail_h = int(avail["h"])

        # Edge minimum normal width is ~500px; keep left sleek and give right ~74% for SystemEver grid
        left_w = max(500, min(520, int(avail_w * 0.27)))
        right_w = max(860, avail_w - left_w)

        self._set_window_bounds_unlocked(self._ui_context, self._ui_page, avail_l, avail_t, left_w, avail_h, state="normal")
        self._set_window_bounds_unlocked(self._context, erp_page, avail_l + left_w, avail_t, right_w, avail_h, state="normal")
        try:
            erp_page.bring_to_front()
            self._ui_page.bring_to_front()
        except Exception:
            pass
        return {
            "ok": True,
            "mode": "side_by_side",
            "left_width": left_w,
            "right_width": right_w,
            "height": avail_h,
        }

    def start_workspace(self, ui_url: str, site: str = "pms") -> dict[str, Any]:
        """Launch Left UI (native pywebview if attached, else Edge) + Right SystemEver ERP Window."""
        erp_url = ERP_URLS.get(site, ERP_URLS["pms"])

        def _work() -> dict[str, Any]:
            self._ensure_browser_unlocked()

            erp_page = self._find_erp_page_unlocked(pump=True)
            if erp_page is None:
                erp_page = self._context.new_page()
                self._erp_page = erp_page
            erp_page.goto(erp_url, wait_until="domcontentloaded")

            # Native pywebview left UI mode: do NOT spawn a second msedge.exe!
            if self._native_ui_window is not None:
                layout = self._arrange_windows_unlocked()
                self._refresh_cached_status_unlocked()
                return {
                    "launched": True,
                    "ui_url": ui_url,
                    "erp_url": self._erp_page.url,
                    "layout": layout,
                }

            avail = erp_page.evaluate(
                "() => ({ l: screen.availLeft || 0, t: screen.availTop || 0, w: screen.availWidth, h: screen.availHeight })"
            )
            avail_w = int(avail.get("w") or 1920)

            if avail_w >= 1360:
                self._side_by_side = True
                if not self._is_ui_alive_unlocked():
                    self._ui_browser = self._playwright.chromium.launch(
                        channel="msedge",
                        headless=False,
                        args=["--disable-blink-features=AutomationControlled"],
                    )
                    self._ui_context = self._ui_browser.new_context(no_viewport=True)
                    self._ui_page = self._ui_context.new_page()
                    self._ui_page.goto(ui_url, wait_until="domcontentloaded")
                layout = self._arrange_windows_unlocked()
            else:
                self._side_by_side = False
                if not self._is_ui_alive_unlocked():
                    self._ui_context = self._context
                    self._ui_page = self._context.new_page()
                    self._ui_page.goto(ui_url, wait_until="domcontentloaded")
                layout = self._arrange_windows_unlocked()

            self._refresh_cached_status_unlocked()
            return {
                "launched": True,
                "ui_url": self._ui_page.url,
                "erp_url": self._erp_page.url,
                "layout": layout,
            }

        return self.execute(_work)

    def arrange_side_by_side(self) -> dict[str, Any]:
        return self.execute(self._arrange_windows_unlocked)

    def launch_or_focus_erp(self, site: str = "pms", navigate_if_different: bool = False) -> dict[str, Any]:
        erp_url = ERP_URLS.get(site, ERP_URLS["pms"])

        def _work() -> dict[str, Any]:
            self._ensure_browser_unlocked()
            erp_page = self._find_erp_page_unlocked(pump=True)
            if erp_page is None:
                self._erp_page = self._context.new_page()
                self._erp_page.goto(erp_url, wait_until="domcontentloaded")
                if self._side_by_side:
                    self._arrange_windows_unlocked()
            else:
                self._erp_page = erp_page
                if navigate_if_different and not self._erp_page.url.startswith(erp_url):
                    self._erp_page.goto(erp_url, wait_until="domcontentloaded")
            try:
                self._erp_page.bring_to_front()
            except Exception:
                pass
            self._refresh_cached_status_unlocked()
            return {
                "launched": True,
                "url": self._erp_page.url,
                "page_count": len(self._context.pages),
            }

        return self.execute(_work)

    def auto_login_and_open_voucher(
        self,
        site: str,
        user_id: str,
        password: str,
        focus_ui_after: bool = True,
    ) -> dict[str, Any]:
        """
        Log in to SystemEver ERP and navigate automatically to [회계 -> [ESS] 회계 -> 전표입력].
        Never clicks Save or Approval Submit.
        """
        from erp.voucher_filler import inspect_context

        erp_url = ERP_URLS.get(site, ERP_URLS["pms"])

        def _work() -> dict[str, Any]:
            self._ensure_browser_unlocked()
            erp_page = self._find_erp_page_unlocked(pump=True)
            if erp_page is None:
                erp_page = self._context.new_page()
                self._erp_page = erp_page
                erp_page.goto(erp_url, wait_until="domcontentloaded", timeout=30000)
                if self._side_by_side:
                    self._arrange_windows_unlocked()
            else:
                self._erp_page = erp_page
                if not (erp_page.url or "").lower().startswith(erp_url.lower()):
                    erp_page.goto(erp_url, wait_until="domcontentloaded", timeout=30000)

            def _aborted_closed() -> dict[str, Any]:
                self._is_alive_unlocked(pump=True)
                self._refresh_cached_status_unlocked()
                return {
                    "ok": False,
                    "logged_in": False,
                    "voucher_ready": False,
                    "message": "ERP 창이 닫혔습니다. 'ERP 열기'를 다시 눌러주세요.",
                }

            try:
                erp_page.bring_to_front()
            except Exception:
                pass

            # Fast path: skip heavy inspect_context() when login inputs are already visible
            fast_on_login = False
            try:
                fast_on_login = (
                    erp_page.locator("#txtLoginId:visible").count() > 0
                    and erp_page.locator("#inputLoginPwd:visible").count() > 0
                )
            except Exception:
                fast_on_login = False

            if not fast_on_login:
                pre_diag = inspect_context(self._context)
                if pre_diag.get("main_voucher_found"):
                    if focus_ui_after and self._ui_page is not None and not self._ui_page.is_closed():
                        try:
                            self._ui_page.bring_to_front()
                        except Exception:
                            pass
                    self._refresh_cached_status_unlocked()
                    return {
                        "ok": True,
                        "logged_in": True,
                        "voucher_ready": True,
                        "identity": pre_diag.get("identity", {}),
                        "message": "전표입력 화면이 이미 연결되어 있습니다.",
                    }

            on_login_page = fast_on_login
            if not on_login_page:
                deadline = time.time() + 10.0
                while time.time() < deadline:
                    if not self._pump_page_alive_unlocked(erp_page):
                        return _aborted_closed()
                    try:
                        if erp_page.locator("#txtLoginId:visible").count() > 0 and erp_page.locator("#inputLoginPwd:visible").count() > 0:
                            on_login_page = True
                            break
                        if erp_page.get_by_text("회계", exact=True).count() > 0 or erp_page.get_by_text("전표입력", exact=True).count() > 0:
                            on_login_page = False
                            break
                    except Exception:
                        if not self._pump_page_alive_unlocked(erp_page):
                            return _aborted_closed()
                    time.sleep(0.18)

            if on_login_page:
                erp_page.locator("#txtLoginId").fill(user_id)
                erp_page.locator("#inputLoginPwd").fill(password)
                erp_page.locator("button:has-text('로그인'), a:has-text('로그인'), input[value='로그인']").first.click()

                login_deadline = time.time() + 18.0
                logged_in = False
                while time.time() < login_deadline:
                    time.sleep(0.22)
                    if not self._pump_page_alive_unlocked(erp_page):
                        return _aborted_closed()
                    try:
                        still_login = erp_page.locator("#inputLoginPwd:visible").count() > 0
                        if not still_login:
                            logged_in = True
                            break
                        err_text = erp_page.evaluate("""() => {
                            const els = [...document.querySelectorAll('.text-danger, .error, .err, span, p, div')];
                            for (const el of els) {
                                const t = (el.textContent || '').trim();
                                if (t.length > 4 && t.length < 80 && /(일치하지|올바르지|사용할 수 있습니다|실패|잠금|오류)/.test(t)) {
                                    const r = el.getBoundingClientRect();
                                    if (r.width > 0 && r.height > 0) return t;
                                }
                            }
                            return '';
                        }""")
                        if err_text:
                            self._refresh_cached_status_unlocked()
                            return {
                                "ok": False,
                                "logged_in": False,
                                "voucher_ready": False,
                                "message": f"자동 로그인 실패: {err_text}",
                            }
                    except Exception:
                        if not self._pump_page_alive_unlocked(erp_page):
                            return _aborted_closed()

                if not logged_in:
                    self._refresh_cached_status_unlocked()
                    return {
                        "ok": False,
                        "logged_in": False,
                        "voucher_ready": False,
                        "message": "로그인 완료를 확인하지 못했습니다. 오른쪽 ERP 화면을 확인해 주세요.",
                    }
                # Poll briefly for main shell ('회계' / '전표입력') instead of fixed 1.5s sleep
                shell_deadline = time.time() + 3.0
                while time.time() < shell_deadline:
                    try:
                        if erp_page.locator("a.devModuleItem:has-text('회계')").count() > 0 or erp_page.get_by_text("전표입력", exact=True).count() > 0:
                            break
                    except Exception:
                        pass
                    time.sleep(0.15)

            def _click_process_menu_program(program_name: str = "전표입력") -> bool:
                """Click a program tile inside SystemEver's ProcessMenu/Open iframe (works without Favorites)."""
                for f in erp_page.frames:
                    if "processmenu" not in (f.url or "").lower():
                        continue
                    try:
                        clicked = f.evaluate(
                            """(targetName) => {
                                // 1) Match section whose tooltip program name matches targetName -> click .programArea
                                for (const sec of document.querySelectorAll('section')) {
                                    const nameEl = sec.querySelector('#toolTipProgramName, .txtProgramName, .titleArea');
                                    if (nameEl && (nameEl.textContent || '').trim() === targetName) {
                                        const area = sec.querySelector('.programArea, [ng-click], a, button');
                                        if (area) { area.click(); return true; }
                                    }
                                }
                                // 2) Direct visible match inside ProcessMenu
                                for (const el of document.querySelectorAll('a, button, div.programArea, span')) {
                                    if ((el.textContent || '').trim() === targetName) {
                                        const r = el.getBoundingClientRect();
                                        if (r.width > 0 && r.height > 0) { el.click(); return true; }
                                    }
                                }
                                return false;
                            }""",
                            program_name,
                        )
                        if clicked:
                            return True
                    except Exception:
                        continue
                return False

            def _click_visible_voucher_text() -> bool:
                # 1) ProcessMenu tile (works for all accounts even without favorites)
                if _click_process_menu_program("전표입력"):
                    return True
                # 2) Top Favorites bar or visible menu link
                for f in erp_page.frames:
                    try:
                        loc = f.get_by_text("전표입력", exact=True)
                        for i in range(loc.count()):
                            el = loc.nth(i)
                            box = el.bounding_box()
                            if box and box["width"] > 0 and box["height"] > 0:
                                el.click()
                                return True
                    except Exception:
                        continue
                return False

            navigated = _click_visible_voucher_text()
            if not navigated:
                try:
                    # Step A: Click left module icon '회계'
                    acct_clicked = False
                    for sel in ("a.devModuleItem:has-text('회계')",):
                        try:
                            loc = erp_page.locator(sel).first
                            if loc.count() > 0 and loc.is_visible(timeout=3000):
                                loc.click()
                                acct_clicked = True
                                break
                        except Exception:
                            pass
                    if not acct_clicked:
                        acct = erp_page.get_by_text("회계", exact=True).first
                        if acct.is_visible(timeout=4000):
                            acct.click()
                            acct_clicked = True
                    if acct_clicked:
                        menu_deadline = time.time() + 3.0
                        while time.time() < menu_deadline:
                            try:
                                if erp_page.locator("#programMenuList .devDepthTitle:has-text('ESS')").count() > 0:
                                    break
                            except Exception:
                                pass
                            time.sleep(0.15)

                    # Step B: Click '[ESS] 회계' / '[ESS회계]' in #programMenuList
                    ess_clicked = False
                    for sel in (
                        "#programMenuList .devDepthTitle:has-text('ESS')",
                        "text=/\\[ESS\\]\\s*회계|\\[ESS회계\\]|ESS\\s*회계/i",
                    ):
                        try:
                            loc = erp_page.locator(sel)
                            for i in range(loc.count()):
                                el = loc.nth(i)
                                box = el.bounding_box()
                                if box and box["width"] > 0 and box["height"] > 0:
                                    el.click()
                                    ess_clicked = True
                                    break
                            if ess_clicked:
                                break
                        except Exception:
                            continue
                    if ess_clicked:
                        pm_deadline = time.time() + 3.5
                        while time.time() < pm_deadline:
                            if _click_process_menu_program("전표입력"):
                                navigated = True
                                break
                            time.sleep(0.18)

                    # Step C: Wait for ProcessMenu/Open iframe and click '전표입력' .programArea
                    if not navigated:
                        nav_deadline = time.time() + 6.0
                        while time.time() < nav_deadline:
                            if _click_process_menu_program("전표입력") or _click_visible_voucher_text():
                                navigated = True
                                break
                            time.sleep(0.22)
                except Exception:
                    logging.exception("Failed during 회계 -> [ESS] 회계 -> 전표입력 navigation")

            voucher_deadline = time.time() + 12.0
            final_diag = inspect_context(self._context)
            while not final_diag.get("main_voucher_found") and time.time() < voucher_deadline:
                if not self._pump_page_alive_unlocked(erp_page):
                    return _aborted_closed()
                time.sleep(0.28)
                final_diag = inspect_context(self._context)

            if focus_ui_after and final_diag.get("main_voucher_found") and self._ui_page is not None and not self._ui_page.is_closed():
                try:
                    self._ui_page.bring_to_front()
                except Exception:
                    pass

            self._refresh_cached_status_unlocked()
            ready = bool(final_diag.get("main_voucher_found"))
            return {
                "ok": ready,
                "logged_in": True,
                "voucher_ready": ready,
                "identity": final_diag.get("identity", {}),
                "message": "자동 로그인 및 전표입력 화면 연결 완료!" if ready else "로그인 완료. 오른쪽 ERP에서 전표입력 메뉴를 클릭해 주세요.",
            }

        return self.execute(_work)

    def get_context_unlocked(self):
        if not self._is_alive_unlocked(pump=True):
            raise RuntimeError("오른쪽 ERP 브라우저가 닫혀 있습니다. 상단의 'ERP 열기'를 클릭하세요.")
        return self._context

    def _render_pdf_via_cdp_context_unlocked(self, context, html: str, restore_page=None) -> bytes:
        """Render PDF in ~0.25s via CDP Page.printToPDF on an already-running Edge browser (no extra process spawn)."""
        pdf_page = context.new_page()
        try:
            pdf_page.set_content(html, wait_until="load")
            cdp = context.new_cdp_session(pdf_page)
            res = cdp.send(
                "Page.printToPDF",
                {
                    "printBackground": True,
                    "paperWidth": 8.27,
                    "paperHeight": 11.69,
                    "marginTop": 0.55,
                    "marginBottom": 0.55,
                    "marginLeft": 0.55,
                    "marginRight": 0.55,
                    "preferCSSPageSize": True,
                },
            )
            return base64.b64decode(res["data"])
        finally:
            try:
                pdf_page.close()
            except Exception:
                pass
            if restore_page is not None:
                try:
                    if not restore_page.is_closed():
                        restore_page.bring_to_front()
                except Exception:
                    pass

    def render_pdf_bytes(self, html: str) -> bytes:
        def _work() -> bytes:
            from playwright.sync_api import sync_playwright

            errors: list[str] = []

            # Tier 1: Fast zero-spawn CDP Page.printToPDF on already-open UI/ERP Edge window
            for label, ctx, restore in (
                ("ui-edge-cdp", self._ui_context if (self._ui_context is not None and self._is_ui_alive_unlocked()) else None, self._ui_page),
                ("erp-edge-cdp", self._context if self._is_alive_unlocked() else None, self._erp_page),
            ):
                if ctx is None:
                    continue
                try:
                    return self._render_pdf_via_cdp_context_unlocked(ctx, html, restore_page=restore)
                except Exception as exc:
                    logging.warning("PDF render fallback (%s) failed: %s", label, exc)
                    errors.append(f"{label}: {exc}")

            # Tier 2 & 3: Headless Edge -> Headless Chrome fallback
            if self._playwright is None:
                self._playwright = sync_playwright().start()

            launch_args = ["--no-sandbox", "--disable-gpu", "--disable-extensions", "--disable-dev-shm-usage"]
            for channel in ("msedge", "chrome"):
                try:
                    pdf_browser = self._playwright.chromium.launch(
                        channel=channel,
                        headless=True,
                        args=launch_args,
                    )
                    try:
                        page = pdf_browser.new_page()
                        page.set_content(html, wait_until="load")
                        return page.pdf(
                            format="A4",
                            print_background=True,
                            margin={"top": "14mm", "right": "14mm", "bottom": "14mm", "left": "14mm"},
                        )
                    finally:
                        pdf_browser.close()
                except Exception as exc:
                    logging.warning("PDF render fallback (%s headless) failed: %s", channel, exc)
                    errors.append(f"{channel}-headless: {exc}")

            raise RuntimeError("PDF 렌더링 실패 (" + " | ".join(errors) + ")")

        return self.execute(_work)

    def status(self) -> dict[str, Any]:
        return dict(self._cached_status)

    def has_browser_closed_after_launch(self) -> bool:
        if not self._launched_once:
            return False

        def _check() -> bool:
            ui_open = self._is_ui_alive_unlocked(pump=True)
            erp_alive = self._is_alive_unlocked(pump=True)
            erp_open = erp_alive and (self._find_erp_page_unlocked() is not None)
            self._refresh_cached_status_unlocked()
            # Shut down server & Playwright driver once all user Edge windows are closed
            return (not ui_open) and (not erp_open)

        try:
            return self.execute(_check)
        except Exception:
            return True

    def close(self) -> None:
        if not self._running:
            return

        def _work() -> None:
            self._close_ui_browser_unlocked()
            self._close_erp_browser_unlocked()
            if self._playwright is not None:
                try:
                    self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            self._running = False

        try:
            self.execute(_work)
        except Exception:
            self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
