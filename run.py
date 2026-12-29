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
from core.preferences import get_app_data_dir, load_preferences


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


def find_free_port(preferred: int = 8765) -> int:
    for port in (preferred, *range(8766, 8795)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def main() -> None:
    _setup_background_logging()
    import uvicorn
    from web.server import app, browser_mgr

    if "--check" in sys.argv:
        print("OK: run.py & web.server ready")
        return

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

        # Auto-shutdown background server & Playwright/Edge processes cleanly once user closes Edge
        while not server.should_exit:
            time.sleep(1.5)
            if browser_mgr.has_browser_closed_after_launch():
                logging.info("Edge closed by user; shutting down background server and Playwright driver.")
                try:
                    browser_mgr.close()
                except Exception:
                    logging.exception("Error during browser_mgr.close()")
                server.should_exit = True

                def _force_exit_watchdog() -> None:
                    time.sleep(6.0)
                    logging.warning("Graceful shutdown timed out; forcing process exit.")
                    os._exit(0)

                threading.Thread(target=_force_exit_watchdog, name="ShutdownWatchdog", daemon=True).start()
                break

    threading.Thread(target=_lifecycle_worker, name="WorkspaceLifecycle", daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
