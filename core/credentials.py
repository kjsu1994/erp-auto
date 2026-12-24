from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
from pathlib import Path
from typing import Any

from core.preferences import get_app_data_dir

CRED_PATH = get_app_data_dir() / "credentials.dpapi"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = (ctypes.c_byte * len(plaintext)).from_buffer_copy(plaintext)
    in_blob = _DATA_BLOB(len(plaintext), buf)
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "IMT_ERP_AUTO",
        None,
        None,
        None,
        0,  # Current Windows user scope only
        ctypes.byref(out_blob),
    ):
        raise OSError("Windows DPAPI 암호화에 실패했습니다.")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = (ctypes.c_byte * len(ciphertext)).from_buffer_copy(ciphertext)
    in_blob = _DATA_BLOB(len(ciphertext), buf)
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise OSError("Windows DPAPI 복호화에 실패했습니다.")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def save_credentials(
    user_id: str,
    password: str | None,
    auto_login: bool = True,
    path: Path | None = None,
) -> dict[str, Any]:
    target = path or CRED_PATH
    uid = user_id.strip()
    if not uid:
        raise ValueError("ERP 아이디를 입력하세요.")

    pw = password
    if not pw:
        existing = load_credentials(path=target)
        if existing and existing.get("password"):
            pw = existing["password"]
        else:
            raise ValueError("ERP 비밀번호를 입력하세요.")

    payload = json.dumps(
        {"user_id": uid, "password": pw, "auto_login": bool(auto_login)},
        ensure_ascii=False,
    ).encode("utf-8")
    encrypted = _dpapi_protect(payload)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encrypted)
    return {"saved": True, "user_id": uid, "auto_login": bool(auto_login)}


def load_credentials(path: Path | None = None) -> dict[str, Any] | None:
    target = path or CRED_PATH
    if not target.exists():
        return None
    try:
        raw = target.read_bytes()
        if not raw:
            return None
        decrypted = _dpapi_unprotect(raw)
        data = json.loads(decrypted.decode("utf-8"))
        if isinstance(data, dict) and data.get("user_id") and data.get("password"):
            return {
                "user_id": str(data["user_id"]),
                "password": str(data["password"]),
                "auto_login": bool(data.get("auto_login", True)),
            }
    except Exception:
        return None
    return None


def get_credential_status(path: Path | None = None) -> dict[str, Any]:
    """Return non-sensitive metadata ONLY (never returns password)."""
    creds = load_credentials(path=path)
    if not creds:
        return {"saved": False, "user_id": "", "auto_login": False}
    return {
        "saved": True,
        "user_id": creds["user_id"],
        "auto_login": creds["auto_login"],
    }


def delete_credentials(path: Path | None = None) -> dict[str, Any]:
    target = path or CRED_PATH
    if target.exists():
        target.unlink()
    return {"saved": False, "user_id": "", "auto_login": False}
