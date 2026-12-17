"""SEC-004: the ops login token must not be the key that signs role sessions."""

from __future__ import annotations

from fastapi.testclient import TestClient

from bot.api_deps import issue_role_session, runtime_config_errors
from bot.fastapi_app import app
from tests.helpers import eligible_provider, use_temp_store


def test_login_token_cannot_forge_sessions_when_signing_secret_is_set(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "ops-login-token-xxxxxxxxxxxxxxxx")
    monkeypatch.setenv("POMICH_PROVIDER_SESSION_SECRET", "signing-secret-yyyyyyyyyyyyyyyy")
    eligible_provider("p-sec")
    client = TestClient(app)

    forged = issue_role_session("provider", "p-sec", "ops-login-token-xxxxxxxxxxxxxxxx")
    denied = client.get("/api/providers/p-sec/offers", headers={"Authorization": f"Bearer {forged['accessToken']}"})
    assert denied.status_code == 401

    issued = client.post("/api/auth/provider/session", headers={"X-POMICH-Provider-Token": "ops-login-token-xxxxxxxxxxxxxxxx"},
                         json={"providerId": "p-sec"})
    assert issued.status_code == 200
    allowed = client.get("/api/providers/p-sec/offers", headers={"Authorization": f"Bearer {issued.json()['accessToken']}"})
    assert allowed.status_code == 200


def test_production_rejects_signing_secret_equal_to_login_token(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", "same-value-zzzzzzzzzzzzzzzzzzzzzz")
    monkeypatch.setenv("POMICH_ADMIN_SESSION_SECRET", "same-value-zzzzzzzzzzzzzzzzzzzzzz")
    assert any("POMICH_ADMIN_SESSION_SECRET must differ" in error for error in runtime_config_errors())


def test_production_requires_dedicated_signing_secrets(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    for name in ("POMICH_ADMIN_SESSION_SECRET", "POMICH_PROVIDER_SESSION_SECRET"):
        monkeypatch.delenv(name, raising=False)
    errors = runtime_config_errors()
    for name in ("POMICH_ADMIN_SESSION_SECRET", "POMICH_PROVIDER_SESSION_SECRET"):
        assert any(f"{name} must be a non-placeholder secret" in error for error in errors)


def test_production_rejects_cross_role_secret_reuse(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    shared = "same-cross-role-secret-xxxxxxxxxxxxxxxx"
    monkeypatch.setenv("POMICH_ADMIN_SESSION_SECRET", shared)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", shared)
    assert any("must be distinct" in error for error in runtime_config_errors())
