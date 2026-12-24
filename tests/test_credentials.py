from __future__ import annotations

from pathlib import Path

from core.credentials import (
    delete_credentials,
    get_credential_status,
    load_credentials,
    save_credentials,
)


def test_dpapi_credentials_roundtrip_and_no_plaintext(tmp_path: Path):
    cred_file = tmp_path / "credentials.dpapi"
    assert get_credential_status(path=cred_file) == {"saved": False, "user_id": "", "auto_login": False}

    status = save_credentials("tester@imtplus.com", "MySecretPass123!", auto_login=True, path=cred_file)
    assert status == {"saved": True, "user_id": "tester@imtplus.com", "auto_login": True}
    assert cred_file.exists()

    # Raw encrypted file on disk must NOT contain plaintext password or email
    raw = cred_file.read_bytes()
    assert b"MySecretPass123!" not in raw
    assert b"tester@imtplus.com" not in raw

    # Public status must NEVER expose password
    pub = get_credential_status(path=cred_file)
    assert "password" not in pub
    assert pub == {"saved": True, "user_id": "tester@imtplus.com", "auto_login": True}

    # Internal backend load decrypts accurately
    loaded = load_credentials(path=cred_file)
    assert loaded == {"user_id": "tester@imtplus.com", "password": "MySecretPass123!", "auto_login": True}

    # Updating auto_login without re-typing password preserves existing password
    save_credentials("tester@imtplus.com", None, auto_login=False, path=cred_file)
    loaded2 = load_credentials(path=cred_file)
    assert loaded2 == {"user_id": "tester@imtplus.com", "password": "MySecretPass123!", "auto_login": False}

    # Delete removes file cleanly
    delete_credentials(path=cred_file)
    assert not cred_file.exists()
    assert load_credentials(path=cred_file) is None
