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


def get_default_output_dir() -> Path:
    app_dir = get_app_root_dir()
    app_dir.mkdir(parents=True, exist_ok=True)
    return app_dir


def resolve_output_dir(raw: str | None) -> Path:
    text = str(raw or "").strip()
    if not text or text == "." or "pytest-of-" in text.lower():
        return get_default_output_dir()
    p = Path(text)
    if not p.is_absolute():
        p = (get_app_root_dir() / p).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


PREFS_PATH = get_app_data_dir() / "preferences.json"

DEFAULT_PREFS: dict[str, Any] = {
    "erp_site": "pms",
    "employee_name": "",
    "employee_type": "일반",
    "department_name": "",
    "account_class_mode": "auto",
    "fuel_type": "휘발유·경유",
    "fuel_unit_price": 0,
    "output_dir": ".",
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
    if not out_dir or "pytest-of-" in out_dir.lower():
        data["output_dir"] = "."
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
        recents: list[dict[str, str]] = [
            item for item in data.get("recent_projects", []) if item.get("code") != code
        ]
        recents.insert(0, {"code": code, "name": name})
        data["recent_projects"] = recents[:15]

    PREFS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data
