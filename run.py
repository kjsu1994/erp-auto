from __future__ import annotations

import ctypes
import logging
import os
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.credentials import load_credentials
from core.paths import get_resource_root
from core.preferences import get_app_data_dir, load_preferences
from erp.approval_workflow import cleanup_ephemeral_temp_dirs
from erp.browser_manager import compute_side_by_side_bounds, get_primary_work_area


def _setup_background_logging() -> Path:
    log_path = get_app_data_dir() / "app.log"
    if sys.stdout is None or sys.stderr is None:
        log_file = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        encoding="utf-8",
    )
    return log_path


SINGLE_INSTANCE_MUTEX_NAME = "Local\\IMT_ERP_Settlement_Auto_SingleInstance"
ERROR_ALREADY_EXISTS = 183
_INSTANCE_MUTEX_HANDLE: int | None = None


def _focus_existing_app_window() -> bool:
    """Restore and bring an already-running IMT 정산 자동화 window to the foreground."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "IMT 출장·외근 정산 자동화")
        if not hwnd:
            found: list[int] = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def _cb(h, _lp):
                if user32.IsWindowVisible(h):
                    n = user32.GetWindowTextLengthW(h)
                    if n > 0:
                        buf = ctypes.create_unicode_buffer(n + 1)
                        user32.GetWindowTextW(h, buf, n + 1)
                        if "IMT 출장·외근 정산 자동화" in buf.value:
                            found.append(int(h))
                            return False
                return True

            user32.EnumWindows(_cb, 0)
            hwnd = found[0] if found else 0

        if hwnd:
            SW_RESTORE = 9
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def _acquire_single_instance_mutex() -> tuple[bool, int | None]:
    """
    Create a per-user Windows named mutex to prevent duplicate EXE launches.
    Returns (acquired, handle). When already running, focuses the existing window and returns (False, None).
    """
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX_NAME)
        if not handle:
            return True, None
        if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            _focus_existing_app_window()
            return False, None
        return True, int(handle)
    except Exception:
        return True, None


def _release_single_instance_mutex(handle: int | None) -> None:
    if not handle:
        return
    try:
        ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


def find_free_port(preferred: int = 8765) -> int:
    for port in (preferred, *range(8766, 8795)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def _start_shutdown_watchdog(timeout_sec: float = 6.0) -> None:
    def _watchdog() -> None:
        time.sleep(timeout_sec)
        logging.warning("Graceful shutdown timed out; forcing process exit.")
        os._exit(0)

    threading.Thread(target=_watchdog, name="ShutdownWatchdog", daemon=True).start()


def _run_edge_fallback(server, browser_mgr, ui_url: str, site: str) -> None:
    """Fallback launcher using 2 Edge windows when pywebview/WebView2 is unavailable or --edge-ui is passed."""

    def _lifecycle_worker() -> None:
        deadline = time.time() + 15
        while not server.started and time.time() < deadline:
            time.sleep(0.1)
        try:
            browser_mgr.start_workspace(ui_url, site=site)
            creds = load_credentials()
            if creds and creds.get("auto_login"):
                logging.info("Saved credentials found; running auto-login + open voucher...")
                res = browser_mgr.auto_login_and_open_voucher(
                    site=site,
                    user_id=creds["user_id"],
                    password=creds["password"],
                    focus_ui_after=True,
                )
                logging.info("Auto-login result: %s", res.get("message"))
        except Exception as exc:
            logging.exception("Failed to launch Edge workspace")
            try:
                ctypes.windll.user32.MessageBoxW(
                    None,
                    f"Edge 브라우저를 시작하지 못했습니다:\n{exc}",
                    "IMT 출장·외근 정산 자동화",
                    0x10,
                )
            except Exception:
                pass
            server.should_exit = True
            return

        while not server.should_exit:
            time.sleep(1.5)
            if browser_mgr.has_browser_closed_after_launch():
                logging.info("Edge closed by user; shutting down background server and Playwright driver.")
                try:
                    browser_mgr.close()
                except Exception:
                    logging.exception("Error during browser_mgr.close()")
                cleanup_ephemeral_temp_dirs()
                server.should_exit = True
                _start_shutdown_watchdog(6.0)
                break

    threading.Thread(target=_lifecycle_worker, name="WorkspaceLifecycle", daemon=True).start()
    server.run()


def main() -> None:
    _setup_background_logging()
    import uvicorn
    from web.server import app, browser_mgr

    if "--check" in sys.argv:
        try:
            import webview  # noqa: F401
        except Exception as exc:
            print(f"WARN: pywebview import check: {exc}")
        print("OK: run.py & web.server ready")
        return

    global _INSTANCE_MUTEX_HANDLE
    mutex_handle: int | None = None
    if "--allow-multi" not in sys.argv:
        acquired, mutex_handle = _acquire_single_instance_mutex()
        if not acquired:
            logging.info("Another instance is already running; focused existing window and exiting.")
            return
        _INSTANCE_MUTEX_HANDLE = mutex_handle

    try:
        _run_app(uvicorn, app, browser_mgr)
    finally:
        _release_single_instance_mutex(mutex_handle)
        _INSTANCE_MUTEX_HANDLE = None


def _run_app(uvicorn, app, browser_mgr) -> None:
    port = find_free_port(8765)
    ui_url = f"http://127.0.0.1:{port}"
    site = load_preferences().get("erp_site", "pms")
    logging.info("Starting IMT ERP automation server at %s (site=%s)", ui_url, site)

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_config=None,
        timeout_graceful_shutdown=3,
    )
    server = uvicorn.Server(config)

    use_native_ui = "--edge-ui" not in sys.argv
    webview_mod = None
    if use_native_ui:
        try:
            import webview as _webview

            webview_mod = _webview
        except Exception as exc:
            logging.warning("pywebview unavailable (%s); falling back to Edge UI mode.", exc)
            use_native_ui = False

    if not use_native_ui or webview_mod is None:
        _run_edge_fallback(server, browser_mgr, ui_url, site)
        return

    # Native WebView2 left UI mode: run Uvicorn on a background thread and pywebview on the STA main thread
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    srv_thread = threading.Thread(target=server.run, name="UvicornServer", daemon=True)
    srv_thread.start()

    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.08)
    if not server.started:
        logging.error("Uvicorn server failed to start within 15s")
        return

    work_area = get_primary_work_area()
    bounds = compute_side_by_side_bounds(work_area)
    icon_path = get_resource_root() / "web" / "static" / "logo.ico"
    wv_storage = get_app_data_dir() / "WebView2Profile"
    wv_storage.mkdir(parents=True, exist_ok=True)

    stop_monitor = threading.Event()
    ui_win = webview_mod.create_window(
        title="IMT 출장·외근 정산 자동화",
        url=ui_url,
        x=bounds["avail_l"],
        y=bounds["avail_t"],
        width=bounds["left_w"],
        height=bounds["avail_h"],
        min_size=(460, 620),
        text_select=True,
    )
    browser_mgr.attach_native_ui_window(ui_win, work_area)

    def _startup_erp_and_monitor() -> None:
        try:
            browser_mgr.start_workspace(ui_url, site=site)
            creds = load_credentials()
            if creds and creds.get("auto_login"):
                logging.info("Saved credentials found; running auto-login + open voucher...")
                res = browser_mgr.auto_login_and_open_voucher(
                    site=site,
                    user_id=creds["user_id"],
                    password=creds["password"],
                    focus_ui_after=False,
                )
                logging.info("Auto-login result: %s", res.get("message"))
        except Exception as exc:
            logging.exception("Failed to launch right Edge ERP window")
            try:
                ctypes.windll.user32.MessageBoxW(
                    None,
                    f"오른쪽 Edge ERP 브라우저를 시작하지 못했습니다:\n{exc}",
                    "IMT 출장·외근 정산 자동화",
                    0x10,
                )
            except Exception:
                pass

        # Periodically release closed right ERP Edge process memory while native left window remains open
        while not stop_monitor.wait(2.0):
            browser_mgr.cleanup_closed_erp_if_needed()

    try:
        webview_mod.start(
            _startup_erp_and_monitor,
            gui="edgechromium",
            icon=str(icon_path) if icon_path.is_file() else None,
            storage_path=str(wv_storage),
            private_mode=False,
        )
    except Exception as exc:
        logging.exception("Native WebView2 UI failed (%s); shutting down cleanly.", exc)
    finally:
        logging.info("Left WebView2 app window closed by user; shutting down ERP Edge, Playwright driver, and server.")
        stop_monitor.set()
        browser_mgr.detach_native_ui_window()
        _start_shutdown_watchdog(6.0)
        try:
            browser_mgr.close()
        except Exception:
            logging.exception("Error during browser_mgr.close()")
        cleanup_ephemeral_temp_dirs()
        server.should_exit = True
        srv_thread.join(timeout=4.0)


if __name__ == "__main__":
    main()
