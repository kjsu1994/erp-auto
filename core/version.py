from __future__ import annotations

import json
import urllib.request
from typing import Any

APP_VERSION = "1.5.4"
GITHUB_REPO = "kjsu1994/erp-auto"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"


def parse_version_tuple(tag: str) -> tuple[int, ...]:
    cleaned = str(tag or "").strip().lstrip("vV")
    parts: list[int] = []
    for seg in cleaned.split("."):
        digits = "".join(ch for ch in seg if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else (0,)


def is_newer_version(latest_tag: str, current: str = APP_VERSION) -> bool:
    return parse_version_tuple(latest_tag) > parse_version_tuple(current)


def check_github_latest_release(timeout_sec: float = 3.0) -> dict[str, Any]:
    """
    Query GitHub Releases latest API non-blockingly with a short timeout.
    Never raises on offline / firewall / rate-limit errors.
    """
    base: dict[str, Any] = {
        "current_version": APP_VERSION,
        "latest_version": APP_VERSION,
        "update_available": False,
        "release_url": RELEASES_PAGE_URL,
        "download_url": RELEASES_PAGE_URL,
        "asset_name": "",
        "title": "",
    }
    try:
        req = urllib.request.Request(
            RELEASES_API_URL,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"IMT-ERP-Auto/{APP_VERSION}",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return base

    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return base

    latest_clean = tag.lstrip("vV")
    release_url = str(data.get("html_url") or RELEASES_PAGE_URL).strip()
    download_url = release_url
    asset_name = ""
    for asset in data.get("assets") or []:
        name = str(asset.get("label") or asset.get("name") or "").strip()
        dl = str(asset.get("browser_download_url") or "").strip()
        if dl and (name.lower().endswith(".exe") or dl.lower().endswith(".exe")):
            download_url = dl
            asset_name = name
            break

    return {
        "current_version": APP_VERSION,
        "latest_version": latest_clean,
        "update_available": is_newer_version(tag, APP_VERSION),
        "release_url": release_url,
        "download_url": download_url,
        "asset_name": asset_name,
        "title": str(data.get("name") or tag).strip(),
    }
