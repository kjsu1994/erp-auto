from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def get_app_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    target = base / "IMTPlus" / "erp_auto"
    target.mkdir(parents=True, exist_ok=True)
    return target


from core.paths import get_runtime_root


def get_app_root_dir() -> Path:
    return get_runtime_root()


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".imt_write_probe_{os.getpid()}.tmp"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def _is_ephemeral_temp_dir(path: Path) -> bool:
    low = str(path).lower().replace("/", "\\")
    return "\\appdata\\local\\temp\\" in low or "\\windows\\temp\\" in low


def _fallback_writable_dirs() -> list[tuple[Path, str]]:
    home = Path.home()
    return [
        (home / "Downloads", "다운로드 폴더"),
        (home / "Documents", "문서 폴더"),
        (get_app_data_dir() / "pdfs", "앱 데이터 폴더"),
    ]


def get_browser_download_dir() -> Path:
    """
    Resolve the user's configured browser download folder:
      1) Microsoft Edge's configured download.default_directory (edge://settings/downloads)
      2) Windows Shell Folder 'Downloads' ({374DE290-123F-4565-9164-39C4925E467B})
      3) Path.home() / 'Downloads'
    """
    try:
        edge_prefs = (
            Path(os.environ.get("LOCALAPPDATA") or Path.home())
            / "Microsoft"
            / "Edge"
            / "User Data"
            / "Default"
            / "Preferences"
        )
        if edge_prefs.is_file():
            data = json.loads(edge_prefs.read_text(encoding="utf-8"))
            custom = str((data.get("download") or {}).get("default_directory") or "").strip()
            if custom:
                return Path(custom)
    except Exception:
        pass

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
        ) as key:
            win_dl = str(winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0] or "").strip()
            if win_dl:
                return Path(win_dl)
    except Exception:
        pass

    return Path.home() / "Downloads"


def get_default_output_dir() -> Path:
    preferred = get_browser_download_dir()
    if _is_dir_writable(preferred):
        return preferred
    for candidate, _label in _fallback_writable_dirs():
        if _is_dir_writable(candidate):
            return candidate
    return get_app_root_dir()


def resolve_output_dir_with_fallback(raw: str | None) -> tuple[Path, str]:
    """
    Resolve target PDF output folder and verify actual write permission.
    Default (empty or '.') uses the browser's configured download directory
    (Edge download.default_directory -> Windows Downloads).
    If not writable, falls back to Downloads -> Documents -> AppData\\pdfs.
    Returns (resolved_dir, fallback_reason_or_empty).
    """
    text = str(raw or "").strip()
    if not text or text == "." or "pytest-of-" in text.lower():
        preferred = get_browser_download_dir()
        if _is_dir_writable(preferred):
            return preferred, ""
        reason_prefix = f"기본 다운로드 폴더({preferred})에 쓰기 권한이 없어"
        for candidate, label in _fallback_writable_dirs():
            if _is_dir_writable(candidate):
                return candidate, f"{reason_prefix} {label}({candidate})에 저장했습니다."
        return preferred, ""

    p = Path(text)
    if not p.is_absolute():
        p = (get_app_root_dir() / p).resolve()
    if _is_dir_writable(p):
        return p, ""

    for candidate, label in _fallback_writable_dirs():
        if _is_dir_writable(candidate):
            return candidate, f"지정 폴더({p})에 저장할 수 없어 {label}({candidate})에 저장했습니다."
    p.mkdir(parents=True, exist_ok=True)
    return p, ""


def resolve_output_dir(raw: str | None) -> Path:
    resolved, _notice = resolve_output_dir_with_fallback(raw)
    return resolved


PREFS_PATH = get_app_data_dir() / "preferences.json"
MAX_RECENT_PROJECTS = 3

DEFAULT_PREFS: dict[str, Any] = {
    "erp_site": "pms",
    "employee_name": "",
    "employee_type": "일반",
    "department_name": "",
    "account_class_mode": "auto",
    "fuel_type": "휘발유·경유",
    "fuel_unit_price": 0,
    "output_dir": "",
    "recent_projects": [],
}


def load_preferences() -> dict[str, Any]:
    data = dict(DEFAULT_PREFS)
    if PREFS_PATH.exists():
        try:
            stored = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                data.update(stored)
        except Exception:
            pass
    out_dir = str(data.get("output_dir") or "").strip()
    if (
        not out_dir
        or out_dir == "."
        or "pytest-of-" in out_dir.lower()
        or _is_ephemeral_temp_dir(Path(out_dir))
    ):
        data["output_dir"] = ""
    recents = data.get("recent_projects")
    if isinstance(recents, list):
        data["recent_projects"] = recents[:MAX_RECENT_PROJECTS]
    else:
        data["recent_projects"] = []
    return data


def save_preferences(updates: dict[str, Any]) -> dict[str, Any]:
    data = load_preferences()
    for key in (
        "erp_site",
        "employee_name",
        "employee_type",
        "department_name",
        "account_class_mode",
        "fuel_type",
        "fuel_unit_price",
        "output_dir",
    ):
        if key in updates and updates[key] is not None:
            data[key] = updates[key]

    code = str(updates.get("project_code") or "").strip()
    name = str(updates.get("project_name") or "").strip()
    if code:
        prev_list = data.get("recent_projects", [])
        prev_name = next((str(item.get("name") or "") for item in prev_list if item.get("code") == code), "")
        recents: list[dict[str, str]] = [item for item in prev_list if item.get("code") != code]
        recents.insert(0, {"code": code, "name": name or prev_name})
        data["recent_projects"] = recents[:MAX_RECENT_PROJECTS]

    PREFS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def remove_recent_project(code: str) -> dict[str, Any]:
    target = str(code or "").strip()
    data = load_preferences()
    if target:
        data["recent_projects"] = [
            item for item in data.get("recent_projects", []) if str(item.get("code") or "").strip() != target
        ][:MAX_RECENT_PROJECTS]
        PREFS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data
