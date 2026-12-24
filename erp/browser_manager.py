from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")

ERP_URLS = {
    "pms": "https://pms.systemevererp.com/",
    "mfg": "https://mfg.systemevererp.com/",
}


def _is_ui_url(url: str) -> bool:
    low = (url or "").lower()
    return low.startswith("http://127.0.0.1:") or low.startswith("http://localhost:")


class ErpBrowserManager:
    """
    Owns a single Microsoft Edge browser (launched without persistent profile lock conflicts)
    running on a dedicated worker thread.
    Tab 1: Local settlement Web UI (http://127.0.0.1:xxxx)
    Tab 2: SystemEver ERP (https://pms.systemevererp.com/ or mfg)
    """

    def __init__(self) -> None:
        self._tasks: queue.Queue[tuple[Callable[[], Any], queue.Queue[tuple[bool, Any]]]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._playwright = None
        self._browser = None
        self._context = None
        self._ui_page = None
        self._erp_page = None
        self._running = False
        self._launched_once = False
        self._lock = threading.Lock()
        self._cached_status: dict[str, Any] = {"open": False, "url": "", "page_count": 0}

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

    def _is_alive_unlocked(self) -> bool:
        if self._browser is None or self._context is None:
            return False
        try:
            if not self._browser.is_connected():
                raise RuntimeError("disconnected")
            _ = self._context.pages
            return True
        except Exception:
            self._browser = None
            self._context = None
            self._ui_page = None
            self._erp_page = None
            return False

    def _ensure_browser_unlocked(self) -> None:
        from playwright.sync_api import sync_playwright

        if self._playwright is None:
            self._playwright = sync_playwright().start()

        if not self._is_alive_unlocked():
            self._browser = self._playwright.chromium.launch(
                channel="msedge",
                headless=False,
                args=[
                    "--start-maximized",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            self._context = self._browser.new_context(no_viewport=True)
            self._launched_once = True
            self._ui_page = None
            self._erp_page = None

    def _find_erp_page_unlocked(self):
        if self._erp_page is not None and not self._erp_page.is_closed():
            return self._erp_page
        for page in self._context.pages:
            if not page.is_closed() and not _is_ui_url(page.url):
                self._erp_page = page
                return page
        return None

    def start_workspace(self, ui_url: str, site: str = "pms") -> dict[str, Any]:
        """Launch one Edge window containing both the Web UI tab and the SystemEver ERP tab."""
        erp_url = ERP_URLS.get(site, ERP_URLS["pms"])

        def _work() -> dict[str, Any]:
            self._ensure_browser_unlocked()
            if self._ui_page is None or self._ui_page.is_closed():
                self._ui_page = self._context.new_page()
                self._ui_page.goto(ui_url, wait_until="domcontentloaded")

            erp_page = self._find_erp_page_unlocked()
            if erp_page is None:
                self._erp_page = self._context.new_page()
                self._erp_page.goto(erp_url, wait_until="domcontentloaded")
            else:
                self._erp_page = erp_page

            try:
                self._ui_page.bring_to_front()
                cdp = self._context.new_cdp_session(self._ui_page)
                win = cdp.send("Browser.getWindowForTarget")
                cdp.send("Browser.setWindowBounds", {"windowId": win["windowId"], "bounds": {"windowState": "maximized"}})
            except Exception:
                pass
            self._refresh_cached_status_unlocked()

            return {
                "launched": True,
                "ui_url": self._ui_page.url,
                "erp_url": self._erp_page.url,
                "page_count": len(self._context.pages),
            }

        return self.execute(_work)

    def launch_or_focus_erp(self, site: str = "pms", navigate_if_different: bool = False) -> dict[str, Any]:
        erp_url = ERP_URLS.get(site, ERP_URLS["pms"])

        def _work() -> dict[str, Any]:
            self._ensure_browser_unlocked()
            erp_page = self._find_erp_page_unlocked()
            if erp_page is None:
                self._erp_page = self._context.new_page()
                self._erp_page.goto(erp_url, wait_until="domcontentloaded")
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
            erp_page = self._find_erp_page_unlocked()
            if erp_page is None:
                erp_page = self._context.new_page()
                self._erp_page = erp_page
                erp_page.goto(erp_url, wait_until="domcontentloaded", timeout=30000)
            else:
                self._erp_page = erp_page
                if not (erp_page.url or "").lower().startswith(erp_url.lower()):
                    erp_page.goto(erp_url, wait_until="domcontentloaded", timeout=30000)

            try:
                erp_page.bring_to_front()
            except Exception:
                pass

            # 1) Already on 전표입력?
            pre_diag = inspect_context(self._context)
            if pre_diag.get("main_voucher_found"):
                if focus_ui_after and self._ui_page and not self._ui_page.is_closed():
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

            # 2) Wait briefly for either login form or already-logged-in shell
            deadline = time.time() + 10.0
            on_login_page = False
            while time.time() < deadline:
                try:
                    if erp_page.locator("#txtLoginId:visible").count() > 0 and erp_page.locator("#inputLoginPwd:visible").count() > 0:
                        on_login_page = True
                        break
                    if erp_page.get_by_text("회계", exact=True).count() > 0 or erp_page.get_by_text("전표입력", exact=True).count() > 0:
                        on_login_page = False
                        break
                except Exception:
                    pass
                time.sleep(0.35)

            if on_login_page:
                erp_page.locator("#txtLoginId").fill(user_id)
                erp_page.locator("#inputLoginPwd").fill(password)
                erp_page.locator("button:has-text('로그인'), a:has-text('로그인'), input[value='로그인']").first.click()

                # Wait for dashboard (or detect login failure message)
                login_deadline = time.time() + 18.0
                logged_in = False
                while time.time() < login_deadline:
                    time.sleep(0.5)
                    try:
                        still_login = erp_page.locator("#inputLoginPwd:visible").count() > 0
                        if not still_login:
                            logged_in = True
                            break
                        # Check for inline warning message on login page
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
                        pass

                if not logged_in:
                    self._refresh_cached_status_unlocked()
                    return {
                        "ok": False,
                        "logged_in": False,
                        "voucher_ready": False,
                        "message": "로그인 완료를 확인하지 못했습니다. ERP 탭에서 화면을 확인해 주세요.",
                    }
                time.sleep(1.5)

            # 3) Navigate to 전표입력
            # Strategy A: Top favorite bar "전표입력" (fastest)
            def _click_visible_voucher_text() -> bool:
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
                # Strategy B: Universal path 회계 -> [ESS] 회계 -> 전표입력 (works for all users without favorites)
                try:
                    acct = erp_page.get_by_text("회계", exact=True).first
                    if acct.is_visible(timeout=4000):
                        acct.click()
                        time.sleep(1.0)
                    ess_loc = erp_page.locator("text=/\\[ESS\\]\\s*회계/").first
                    if ess_loc.is_visible(timeout=4000):
                        ess_loc.click()
                        time.sleep(1.8)
                    # Wait up to 6s for 전표입력 icon/text inside ProcessMenu iframe
                    nav_deadline = time.time() + 6.0
                    while time.time() < nav_deadline:
                        if _click_visible_voucher_text():
                            navigated = True
                            break
                        time.sleep(0.4)
                except Exception:
                    pass

            # 4) Wait up to 12s for SS_Row_c (main_voucher) to finish loading
            voucher_deadline = time.time() + 12.0
            final_diag = inspect_context(self._context)
            while not final_diag.get("main_voucher_found") and time.time() < voucher_deadline:
                time.sleep(0.6)
                final_diag = inspect_context(self._context)

            if focus_ui_after and final_diag.get("main_voucher_found") and self._ui_page and not self._ui_page.is_closed():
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
                "message": "자동 로그인 및 전표입력 화면 연결 완료!" if ready else "로그인은 완료되었으나 전표입력 화면 열기에 실패했습니다. ERP 탭에서 전표입력 메뉴를 클릭해 주세요.",
            }

        return self.execute(_work)

    def get_context_unlocked(self):
        if not self._is_alive_unlocked():
            raise RuntimeError("ERP Edge 브라우저가 닫혀 있습니다. 상단의 'ERP 탭 열기'를 클릭하세요.")
        return self._context

    def render_pdf_bytes(self, html: str) -> bytes:
        """Render A4 PDF using an isolated headless Edge instance on the Playwright worker thread."""
        def _work() -> bytes:
            from playwright.sync_api import sync_playwright

            if self._playwright is None:
                self._playwright = sync_playwright().start()
            pdf_browser = self._playwright.chromium.launch(channel="msedge", headless=True)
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

        return self.execute(_work)

    def status(self) -> dict[str, Any]:
        return dict(self._cached_status)

    def has_browser_closed_after_launch(self) -> bool:
        if not self._launched_once:
            return False

        def _check() -> bool:
            if not self._is_alive_unlocked():
                return True
            try:
                return len(self._context.pages) == 0
            except Exception:
                return True

        try:
            return self.execute(_check)
        except Exception:
            return True

    def close(self) -> None:
        if not self._running:
            return

        def _work() -> None:
            if self._context is not None:
                try:
                    self._context.close()
                except Exception:
                    pass
                self._context = None
                self._ui_page = None
                self._erp_page = None
            if self._browser is not None:
                try:
                    self._browser.close()
                except Exception:
                    pass
                self._browser = None
            if self._playwright is not None:
                try:
                    self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None

        try:
            self.execute(_work)
        except Exception:
            pass
        self._running = False
