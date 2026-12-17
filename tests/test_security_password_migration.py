"""SEC-008: plaintext account passwords in env files are upgraded to Argon2id."""

from __future__ import annotations

import json

from bot.api_deps import password_matches
from scripts.ops.hash_account_passwords import upgrade


def test_plaintext_passwords_become_argon2_hashes() -> None:
    env = 'POMICH_RUNTIME=production\nPOMICH_ADMIN_ACCOUNTS=[{"username":"dispatcher","password":"s3cret-pass"}]\n'
    updated, notes = upgrade(env)
    assert "s3cret-pass" not in updated
    line = next(item for item in updated.splitlines() if item.startswith("POMICH_ADMIN_ACCOUNTS="))
    account = json.loads(line.split("=", 1)[1].replace("$$", "$"))[0]
    assert account["passwordHash"].startswith("$argon2id$")
    assert password_matches(account, "s3cret-pass")
    assert notes == ["POMICH_ADMIN_ACCOUNTS: dispatcher plaintext -> argon2id"]


def test_legacy_sha256_is_reported_not_silently_kept() -> None:
    env = 'POMICH_PROVIDER_ACCOUNTS=[{"providerId":"p1","username":"p1","passwordHash":"sha256:abc"}]\n'
    _updated, notes = upgrade(env)
    assert notes == ["POMICH_PROVIDER_ACCOUNTS: p1 has a legacy sha256 hash; set a new password"]


def test_hash_password_never_falls_back_to_sha256(monkeypatch):
    import builtins
    import pytest
    from bot.api_deps import hash_password
    original = builtins.__import__
    def missing_argon(name, *args, **kwargs):
        if name == "argon2":
            raise ImportError("unavailable")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", missing_argon)
    with pytest.raises(RuntimeError, match="Argon2"):
        hash_password("synthetic-test-password")


def test_provider_map_migration_preserves_implicit_identity():
    env = 'POMICH_PROVIDER_ACCOUNTS={"provider-p1":{"username":"partner","password":"synthetic"}}\n'
    updated, _ = upgrade(env)
    account = json.loads(updated.split("=", 1)[1].replace("$$", "$"))[0]
    assert account["providerId"] == "provider-p1"
    assert account["username"] == "partner"
    assert password_matches(account, "synthetic")
