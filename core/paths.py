from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_resource_root() -> Path:
    """Read-only bundled assets root (config, spread_bridge.js, web/static, web/templates)."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def get_runtime_root() -> Path:
    """Writable folder where the user launched the app (.exe folder or erp_auto/ dev folder)."""
    orig_dir = os.environ.get("IMT_ORIG_EXE_DIR", "").strip()
    if orig_dir:
        return Path(orig_dir).resolve()
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
