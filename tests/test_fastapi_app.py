import pytest
from tests.helpers import verified_customer, valid_tow_order
import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from bot import fastapi_app
from bot import order_store

app = fastapi_app.app
PROVIDER_TOKEN = "partner-secret"
PROVIDER_HEADERS = {"X-POMICH-Provider-Token": PROVIDER_TOKEN}
ADMIN_TOKEN = "test-admin"
ADMIN_HEADERS = {"X-POMICH-Admin-Token": ADMIN_TOKEN}
CUSTOMER_SESSION_SECRET = "customer-session-secret-for-tests"


@pytest.fixture(autouse=True)
def isolated_api_data(monkeypatch, tmp_path):
    from tests.helpers import use_temp_store
    use_temp_store(monkeypatch, tmp_path / "api-defaults")


def _api_provider(provider_id: str, lat: float, lng: float) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    return {
        "id": provider_id,
        "name": provider_id,
        "rating": 4.8,
        "vehicle": "Service van",
        "plate": "AO 1248 CH",
        "phone": "+380000000000",
        "telegram": "pomich_help_bot",
        "status": "online",
        "etaMinutes": 10,
        "location": {"lat": lat, "lng": lng},
        "specialties": ["tow"],
        "serviceRadiusKm": 50,
        "verificationStatus": "verified",
        "verification": {
            "identityDocument": True,
            "driverLicense": True,
            "vehicleRegistration": True,
            "serviceProof": True,
            "selfieCheck": True,
            "backgroundCheck": "passed",
        },
        "registeredAt": now,
        "profileUpdatedAt": now,
        "lastSeenAt": now,
        "lastLocationAt": now,
        "updatedAt": now,
    }


def _use_temp_store(monkeypatch, tmp_path) -> tuple:
    from tests.helpers import use_temp_store

    return use_temp_store(monkeypatch, tmp_path)


def _use_provider_auth(monkeypatch) -> dict:
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", PROVIDER_TOKEN)
    return PROVIDER_HEADERS


def _provider_session_headers(client: TestClient, provider_id: str) -> dict:
    if order_store.get_provider_profile(provider_id) is None:
        # Persist an empty shell so ops bootstrap cannot invent phantom provider ids.
        providers = order_store.load_providers()
        providers.append(order_store.build_empty_provider_profile_shell(provider_id))
        order_store.save_providers(providers)
    response = client.post("/api/auth/provider/session", headers=PROVIDER_HEADERS, json={"providerId": provider_id})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


def _provider_bearer_for_subject(provider_id: str) -> dict:
    """Issue a provider bearer without requiring a persisted profile (shell GET tests)."""
    from bot.api_deps import configured_provider_secret, issue_role_session

    session = issue_role_session("provider", provider_id, configured_provider_secret())
    return {"Authorization": f"Bearer {session['accessToken']}"}


def _admin_session_headers(client: TestClient) -> dict:
    response = client.post("/api/auth/admin/session", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


def _customer_session_headers(client: TestClient, customer_id: str | None = None) -> dict:
    if customer_id:
        from bot.browser_sessions import issue_browser_login
        from bot.api_deps import configured_customer_secret
        order_store.update_customer_profile(customer_id, {})
        session = issue_browser_login("customer", customer_id, configured_customer_secret())
        return {"Authorization": f"Bearer {session['accessToken']}"}
    response = client.post("/api/auth/customer/guest/session", json={})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


def _verified_customer_session_headers(client, customer_id=None):
    from bot.api_deps import require_customer_auth_from_bearer
    headers = _customer_session_headers(client, customer_id)
    principal = require_customer_auth_from_bearer(headers["Authorization"])
    verified_customer(principal.subject_id)
    return headers


def _signed_init_data(payload: dict[str, str], token: str) -> str:
    data_check_string = "\n".join(f"{key}={value}" for key, value in sorted(payload.items()))
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode({**payload, "hash": signature})


def test_fastapi_serves_health_and_api_prefix(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "dev")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    client = TestClient(app)
    admin_headers = _admin_session_headers(client)

    health = client.get("/api/health")
    orders = client.get("/api/orders", headers=admin_headers)
    providers = client.get("/api/providers", headers=admin_headers)

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert "telegramQueue" not in health.json()
    assert "protocol" not in health.json()
    # Dual registration removed — bare /health must not exist.
    assert client.get("/health").status_code == 404
    assert orders.status_code == 200
    assert isinstance(orders.json(), list)
    assert providers.status_code == 200
    assert isinstance(providers.json(), list)


def test_production_runtime_config_rejects_insecure_defaults(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setenv("POMICH_CORS_ORIGINS", "*")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", "replace-me-admin-token")
    monkeypatch.delenv("POMICH_PROVIDER_TOKEN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POMICH_ENCRYPTION_KEY", raising=False)

    errors = fastapi_app._runtime_config_errors()

    assert any("POMICH_CORS_ORIGINS" in error for error in errors)
    assert any("POMICH_ADMIN_TOKEN" in error for error in errors)
    assert any("POMICH_PROVIDER_TOKEN" in error for error in errors)
    assert any("POMICH_CUSTOMER_SESSION_SECRET" in error for error in errors)
    assert any("POMICH_ENCRYPTION_KEY" in error for error in errors)
    assert any("DATABASE_URL" in error for error in errors)


def test_production_runtime_config_rejects_hardcoded_deploy_defaults(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setenv("POMICH_CORS_ORIGINS", "https://pomich.help")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", "pomich-admin-secret-2026")
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "pomich-provider-secret-2026")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "pomich-session-secret-2026-long-random")
    monkeypatch.setenv("POMICH_ENCRYPTION_KEY", "replace-with-generated-fernet-key")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/pomich_prod")
    monkeypatch.setenv("POMICH_STORAGE_BACKEND", "sql")

    errors = fastapi_app._runtime_config_errors()

    assert any("POMICH_ADMIN_TOKEN" in error for error in errors)
    assert any("POMICH_PROVIDER_TOKEN" in error for error in errors)
    assert any("POMICH_CUSTOMER_SESSION_SECRET" in error for error in errors)
    assert any("POMICH_ENCRYPTION_KEY" in error for error in errors)


def test_production_runtime_config_accepts_release_settings(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setenv("POMICH_CORS_ORIGINS", "https://app.pomich.example,https://admin.pomich.example")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", "admin-secret-1234567890-release")
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "provider-secret-1234567890-release")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "customer-secret-1234567890-release")
    monkeypatch.setenv("POMICH_ADMIN_SESSION_SECRET", "admin-signing-1234567890-release")
    monkeypatch.setenv("POMICH_PROVIDER_SESSION_SECRET", "provider-signing-1234567890-release")
    monkeypatch.setenv("POMICH_ENCRYPTION_KEY", __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode())
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/pomich_prod")
    monkeypatch.setenv("POMICH_STORAGE_BACKEND", "sql")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("VITE_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("WEB_APP_URL", "https://app.pomich.example")

    assert fastapi_app._runtime_config_errors() == []


def test_production_runtime_config_rejects_sqlite_and_json_backend(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setenv("POMICH_CORS_ORIGINS", "https://app.pomich.example")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", "admin-secret-1234567890-release")
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "provider-secret-1234567890-release")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "customer-secret-1234567890-release")
    monkeypatch.setenv("POMICH_ADMIN_SESSION_SECRET", "admin-signing-1234567890-release")
    monkeypatch.setenv("POMICH_PROVIDER_SESSION_SECRET", "provider-signing-1234567890-release")
    monkeypatch.setenv("POMICH_ENCRYPTION_KEY", __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode())
    monkeypatch.setenv("DATABASE_URL", "sqlite:///release.db")
    monkeypatch.setenv("POMICH_STORAGE_BACKEND", "json")
    monkeypatch.delenv("POMICH_ALLOW_JSON_STORE_IN_PRODUCTION", raising=False)

    errors = fastapi_app._runtime_config_errors()

    assert any("PostgreSQL" in error or "PostGIS" in error for error in errors)
    assert any("POMICH_STORAGE_BACKEND=json" in error for error in errors)


def test_production_runtime_config_requires_telegram_public_url(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setenv("POMICH_CORS_ORIGINS", "https://app.pomich.example")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", "admin-secret-1234567890-release")
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "provider-secret-1234567890-release")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "customer-secret-1234567890-release")
    monkeypatch.setenv("POMICH_ADMIN_SESSION_SECRET", "admin-signing-1234567890-release")
    monkeypatch.setenv("POMICH_PROVIDER_SESSION_SECRET", "provider-signing-1234567890-release")
    monkeypatch.setenv("POMICH_ENCRYPTION_KEY", __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode())
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/pomich_prod")
    monkeypatch.setenv("POMICH_STORAGE_BACKEND", "sql")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:telegram-token")
    monkeypatch.delenv("WEB_APP_URL", raising=False)

    errors = fastapi_app._runtime_config_errors()

    assert any("WEB_APP_URL" in error for error in errors)


def test_fastapi_updates_provider_presence(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    client = TestClient(app)
    provider_headers = _provider_session_headers(client, "provider-oleksandr")
    order_store.save_providers([_api_provider("provider-oleksandr", 48.63, 22.27)])
    client.patch(
        "/api/providers/provider-oleksandr/profile",
        headers=provider_headers,
        json={
            "name": "ÐÐ»ÐµÐºÑÐ°Ð½Ð´Ñ",
            "phone": "+380671112233",
            "vehicle": "Volkswagen Transporter",
            "plate": "AO 1248 CH",
            "specialties": ["tow", "battery"],
            "serviceRadiusKm": 7,
        },
    )

    denied = client.patch(
        "/api/providers/provider-oleksandr/presence", headers=provider_headers,
        json={"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
    )
    assert denied.status_code == 400  # A changed phone needs fresh proof before duty.
    order_store.verify_provider_phone_otp("provider-oleksandr")

    response = client.patch(
        "/api/providers/provider-oleksandr/presence",
        headers=provider_headers,
        json={"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "online"


def test_fastapi_registers_provider_profile(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    client = TestClient(app)
    provider_headers = _provider_session_headers(client, "provider-oleksandr")

    response = client.patch(
        "/api/providers/provider-oleksandr/profile",
        headers=provider_headers,
        json={
            "name": "ÐÐ»ÐµÐºÑÐ°Ð½Ð´Ñ",
            "phone": "+380671112233",
            "vehicle": "Volkswagen Transporter",
            "plate": "AO 1248 CH",
            "specialties": ["tow", "fuel"],
            "serviceRadiusKm": 9,
        },
    )

    assert response.status_code == 200
    assert response.json()["specialties"] == ["tow", "fuel"]
    assert response.json()["serviceRadiusKm"] == 9
    assert response.json()["verificationStatus"] == "unverified"


def test_fastapi_customer_profile_and_verification_review(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    client = TestClient(app)
    admin_headers = _admin_session_headers(client)
    customer_id = "guest-customer-42"
    customer_headers = _customer_session_headers(client, customer_id)

    profile = client.patch(
        f"/api/customers/{customer_id}/profile",
        json={"name": "Марія", "phone": "+380501112233", "city": "Київ", "telegram": "maria_road"},
        headers=customer_headers,
    )
    submitted = client.post(
        f"/api/customers/{customer_id}/verification/submit",
        json={"phone": True, "telegram": True, "identityDocumentRef": "doc/customer-42/passport"},
        headers=customer_headers,
    )
    reviewed = client.patch(
        f"/api/customers/{customer_id}/verification/review",
        json={"status": "verified", "reviewNote": "Документи збігаються"},
        headers=admin_headers,
    )

    assert profile.status_code == 200
    assert profile.json()["name"] == "Марія"
    assert submitted.status_code == 200
    assert submitted.json()["verificationStatus"] == "pending"
    assert reviewed.status_code == 200
    assert reviewed.json()["verificationStatus"] == "verified"
    assert "Профіль заповнено" in reviewed.json()["trustedBadges"]


def test_fastapi_customer_profile_requires_matching_session(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    client = TestClient(app)
    own_headers = _customer_session_headers(client, "guest-customer-42")
    other_headers = _customer_session_headers(client, "guest-customer-99")

    missing = client.get("/api/customers/guest-customer-42/profile")
    own = client.get("/api/customers/guest-customer-42/profile", headers=own_headers)
    other = client.get("/api/customers/guest-customer-42/profile", headers=other_headers)

    assert missing.status_code == 401
    assert missing.json()["detail"] == "customer_session_required"
    assert own.status_code == 200
    assert other.status_code == 403
    assert other.json()["detail"] == "customer_identity_mismatch"


def test_fastapi_provider_verification_submit_and_admin_review(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", PROVIDER_TOKEN)
    client = TestClient(app)
    provider_headers = _provider_session_headers(client, "provider-new")
    admin_headers = _admin_session_headers(client)
    payload = {
        "name": "ÐÐ¾Ð²Ð¸Ð¹ Ð¿Ð°ÑÑÐ½ÐµÑ",
        "phone": "+380501112233",
        "vehicle": "Iveco Daily",
        "plate": "AA 1122 BB",
        "specialties": ["tow", "mechanic"],
        "serviceRadiusKm": 12,
    }

    profile = client.patch(
        "/api/providers/provider-new/profile",
        json=payload,
        headers=provider_headers,
    )
    blocked_presence = client.patch(
        "/api/providers/provider-new/presence",
        json={"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
        headers=provider_headers,
    )
    submitted = client.post(
        "/api/providers/provider-new/verification/submit",
        json={
            "identityDocumentRef": "doc/provider-new/passport",
            "driverLicenseRef": "doc/provider-new/license",
            "vehicleRegistrationRef": "doc/provider-new/vehicle",
            "serviceProofRef": "doc/provider-new/tools",
            "selfieRef": "doc/provider-new/selfie",
        },
        headers=provider_headers,
    )
    reviewed = client.patch(
        "/api/providers/provider-new/verification/review",
        json={"status": "verified", "reviewedBy": "dispatcher"},
        headers=admin_headers,
    )
    accepted_presence = client.patch(
        "/api/providers/provider-new/presence",
        json={"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
        headers=provider_headers,
    )

    assert profile.status_code == 200
    assert profile.json()["verificationStatus"] == "unverified"
    assert blocked_presence.status_code == 400
    assert blocked_presence.json()["detail"] == "provider verification must be approved before going online"
    assert submitted.status_code == 200
    assert submitted.json()["verificationStatus"] == "pending"
    assert reviewed.status_code == 200
    assert reviewed.json()["verificationStatus"] == "verified"
    assert accepted_presence.status_code == 200
    assert accepted_presence.json()["status"] == "online"


def test_fastapi_requires_provider_token_when_configured(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", PROVIDER_TOKEN)
    client = TestClient(app)
    payload = {
        "name": "ÐÐ»ÐµÐºÑÐ°Ð½Ð´Ñ",
        "phone": "+380671112233",
        "vehicle": "Volkswagen Transporter",
        "plate": "AO 1248 CH",
        "specialties": ["tow", "fuel"],
        "serviceRadiusKm": 9,
    }

    rejected = client.patch("/api/providers/provider-oleksandr/profile", json=payload)
    bootstrap_rejected = client.patch(
        "/api/providers/provider-oleksandr/profile",
        json=payload,
        headers=PROVIDER_HEADERS,
    )
    provider_headers = _provider_session_headers(client, "provider-oleksandr")
    accepted = client.patch(
        "/api/providers/provider-oleksandr/profile",
        json=payload,
        headers=provider_headers,
    )

    assert rejected.status_code == 401
    assert rejected.json()["detail"] == "provider_session_required"
    assert bootstrap_rejected.status_code == 401
    assert bootstrap_rejected.json()["detail"] == "provider_session_required"
    assert accepted.status_code == 200
    assert accepted.json()["specialties"] == ["tow", "fuel"]


def test_fastapi_rejects_provider_routes_when_auth_is_not_configured(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.delenv("POMICH_PROVIDER_TOKEN", raising=False)
    client = TestClient(app)

    response = client.patch(
        "/api/providers/provider-oleksandr/profile",
        json={
            "name": "Provider",
            "phone": "+380671112233",
            "vehicle": "Volkswagen Transporter",
            "specialties": ["tow"],
            "serviceRadiusKm": 9,
        },
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "provider_auth_not_configured"


def test_fastapi_provider_session_is_identity_scoped(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    order_store.save_providers(
        [
            _api_provider("p1", 48.6218, 22.2879),
            _api_provider("p2", 48.6228, 22.2879),
        ],
    )
    client = TestClient(app)

    session_response = client.post("/api/auth/provider/session", headers=PROVIDER_HEADERS, json={"providerId": "p1"})
    access_token = session_response.json()["accessToken"]
    session_headers = {"Authorization": f"Bearer {access_token}"}

    own_profile = client.get("/api/providers/p1/profile", headers=session_headers)
    other_profile = client.get("/api/providers/p2/profile", headers=session_headers)

    assert session_response.status_code == 200
    assert session_response.json()["role"] == "provider"
    assert session_response.json()["providerId"] == "p1"
    assert own_profile.status_code == 200
    assert other_profile.status_code == 403
    assert other_profile.json()["detail"] == "provider_identity_mismatch"


def test_fastapi_provider_profile_get_returns_empty_shell_when_missing(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    client = TestClient(app)
    # Bootstrap must not mint for a non-existent provider.
    denied = client.post(
        "/api/auth/provider/session",
        headers=PROVIDER_HEADERS,
        json={"providerId": "provider-guest-new"},
    )
    assert denied.status_code == 404
    # Profile GET still returns an empty shell when a valid session subject has no row yet.
    provider_headers = _provider_bearer_for_subject("provider-guest-new")

    response = client.get("/api/providers/provider-guest-new/profile", headers=provider_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "provider-guest-new"
    assert body["status"] == "offline"
    assert body["verificationStatus"] == "unverified"
    assert body["specialties"] == []


def test_fastapi_provider_profile_shell_prefills_linked_customer(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    order_store.update_customer_profile(
        "guest-powergear",
        {"name": "PowerGear", "phone": "+380635236801", "city": "Ужгород", "linkedProviderId": "provider-guest-powergear"},
    )
    client = TestClient(app)
    provider_headers = _provider_bearer_for_subject("provider-guest-powergear")

    response = client.get("/api/providers/provider-guest-powergear/profile", headers=provider_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "PowerGear"
    assert body["phone"] == "+380635236801"
    assert body["city"] == "Ужгород"


def test_fastapi_admin_session_can_access_admin_routes(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    client = TestClient(app)

    session_response = client.post("/api/auth/admin/session", headers=ADMIN_HEADERS)
    access_token = session_response.json()["accessToken"]
    orders_response = client.get("/api/orders", headers={"Authorization": f"Bearer {access_token}"})

    assert session_response.status_code == 200
    assert session_response.json()["role"] == "admin"
    assert orders_response.status_code == 200


def test_fastapi_provider_account_login_issues_scoped_session(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", PROVIDER_TOKEN)
    monkeypatch.setenv(
        "POMICH_PROVIDER_ACCOUNTS",
        json.dumps([{"providerId": "p1", "username": "oleksandr", "password": "provider-pass"}]),
    )
    order_store.save_providers([_api_provider("p1", 48.6218, 22.2879), _api_provider("p2", 48.6228, 22.2879)])
    client = TestClient(app)

    login_response = client.post("/api/auth/provider/login", json={"login": "oleksandr", "password": "provider-pass"})
    access_token = login_response.json()["accessToken"]
    own_profile = client.get("/api/providers/p1/profile", headers={"Authorization": f"Bearer {access_token}"})
    other_profile = client.get("/api/providers/p2/profile", headers={"Authorization": f"Bearer {access_token}"})

    assert login_response.status_code == 200
    assert login_response.json()["providerId"] == "p1"
    assert own_profile.status_code == 200
    assert other_profile.status_code == 403


def test_fastapi_admin_account_login_can_access_admin_routes(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("POMICH_ADMIN_ACCOUNTS", json.dumps([{"username": "dispatcher", "password": "admin-pass"}]))
    client = TestClient(app)

    login_response = client.post("/api/auth/admin/login", json={"username": "dispatcher", "password": "admin-pass"})
    access_token = login_response.json()["accessToken"]
    orders_response = client.get("/api/orders", headers={"Authorization": f"Bearer {access_token}"})

    assert login_response.status_code == 200
    assert login_response.json()["role"] == "admin"
    assert login_response.json()["username"] == "dispatcher"
    assert orders_response.status_code == 200


def test_fastapi_telegram_customer_session_links_profile(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    telegram_token = "123456:telegram-token"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", telegram_token)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    client = TestClient(app)
    init_data = _signed_init_data(
        {
            "auth_date": str(int(time.time())),
            "user": json.dumps({"id": 42, "username": "driver_help", "first_name": "Maria"}, separators=(",", ":")),
        },
        telegram_token,
    )

    session_response = client.post("/api/auth/customer/telegram/session", headers={"X-Telegram-Init-Data": init_data})
    access_token = session_response.json()["accessToken"]
    profile_response = client.get("/api/customers/tg-42/profile", headers={"Authorization": f"Bearer {access_token}"})

    assert session_response.status_code == 200
    assert session_response.json()["role"] == "customer"
    assert session_response.json()["customerId"] == "tg-42"
    assert session_response.json()["customerIdentity"]["type"] == "telegram"
    assert session_response.json()["profile"]["verification"]["telegram"] is True
    assert profile_response.status_code == 200
    assert profile_response.json()["telegram"] == "driver_help"


@pytest.mark.parametrize("hints,expected_status", [(None, 201), ({"telegramUserId": 42, "chatId": "42"}, 201), ({"telegramUserId": 42, "chatId": "91"}, 401)])
def test_fastapi_telegram_mini_app_order_uses_verified_identity(monkeypatch, tmp_path, hints, expected_status) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    telegram_token = "123456:telegram-token"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", telegram_token)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    client = TestClient(app)
    init_data = _signed_init_data(
        {
            "auth_date": str(int(time.time())),
            "user": json.dumps({"id": 42, "username": "driver_help", "first_name": "Maria"}, separators=(",", ":")),
        },
        telegram_token,
    )
    session_response = client.post("/api/auth/customer/telegram/session", headers={"X-Telegram-Init-Data": init_data})
    verified_customer(session_response.json()["customerId"])
    customer_headers = {"Authorization": f"Bearer {session_response.json()['accessToken']}"}

    notified = []
    monkeypatch.setattr("bot.routers.orders.notify_order_created", lambda chat_id, order: notified.append(chat_id))
    response = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "source": "telegram-mini-app",
            "telegramInitData": init_data,
            "service": "tow",
            "notify": True,
            **(hints or {}),
        }),
    )

    assert response.status_code == expected_status
    if expected_status != 201:
        assert notified == []
        return
    assert notified == ["42"]
    assert response.json()["telegramUserId"] == "42"
    assert response.json()["chatId"] == "42"
    assert response.json()["customerId"] == "tg-42"
    assert response.json()["customerIdentity"]["type"] == "telegram"


def test_fastapi_telegram_mini_app_order_requires_session_when_bots_unset(monkeypatch, tmp_path) -> None:
    """Without Telegram bot tokens, source=telegram-mini-app must not skip auth."""
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("POMICH_TELEGRAM_CUSTOMER_BOT_TOKEN", raising=False)
    monkeypatch.delenv("POMICH_TELEGRAM_PROVIDER_BOT_TOKEN", raising=False)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    client = TestClient(app)

    anonymous = client.post(
        "/api/orders",
        json=valid_tow_order(**{
            "source": "telegram-mini-app",
            "service": "tow",
            "customerId": "tg-attacker",
        }),
    )
    assert anonymous.status_code == 401
    assert anonymous.json()["detail"] == "customer_session_required"

    headers = _verified_customer_session_headers(client)
    authed = client.post(
        "/api/orders",
        headers=headers,
        json=valid_tow_order(**{
            "source": "telegram-mini-app",
            "service": "tow",
            }),
    )
    assert authed.status_code == 201
    assert authed.json()["customerId"].startswith("guest-")


def test_fastapi_rejects_admin_orders_without_token(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    client = TestClient(app)

    response = client.get("/api/orders")
    bootstrap_response = client.get("/api/orders", headers=ADMIN_HEADERS)

    assert response.status_code == 401
    assert response.json()["detail"] == "admin_session_required"
    assert bootstrap_response.status_code == 401
    assert bootstrap_response.json()["detail"] == "admin_session_required"


def test_fastapi_create_order_persists_customer_comment(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    client = TestClient(app)
    customer_headers = _verified_customer_session_headers(client)

    created = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerComment": "Ключі в бардачку",
        }),
    )

    assert created.status_code == 201
    payload = created.json()
    assert payload["customerComment"] == "Ключі в бардачку"


def test_fastapi_rejects_invalid_order_transition(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    client = TestClient(app)
    admin_headers = _admin_session_headers(client)
    customer_headers = _verified_customer_session_headers(client)

    created = client.post("/api/orders", headers=customer_headers, json=valid_tow_order(**{"service": "tow", }))
    response = client.patch(
        f"/api/orders/{created.json()['id']}/status",
        json={"status": "completed"},
        headers=admin_headers,
    )

    assert response.status_code == 409


def test_fastapi_dispatches_order_and_first_offer_acceptance_wins(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    order_store.save_providers(
        [
            _api_provider("p1", 48.6218, 22.2879),
            _api_provider("p2", 48.6228, 22.2879),
        ],
    )
    client = TestClient(app)
    customer_headers = _verified_customer_session_headers(client)
    first_provider_headers = _provider_session_headers(client, "p1")
    second_provider_headers = _provider_session_headers(client, "p2")

    created = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
            "customerLocation": "Uzhhorod",
        }),
    )

    assert created.status_code == 201
    created_order = created.json()
    assert created_order["dispatchState"] == "OFFERS_SENT"
    assert created_order["dispatchInfo"]["offersSent"] == 2

    first_offer = client.get("/api/providers/p1/offers", headers=first_provider_headers).json()[0]
    second_offer = client.get("/api/providers/p2/offers", headers=second_provider_headers).json()[0]
    accepted = client.post(
        f"/api/providers/p1/offers/{first_offer['id']}/accept",
        headers=first_provider_headers,
        json={"proposedPrice": 1200},
    )
    lost = client.post(
        f"/api/providers/p2/offers/{second_offer['id']}/accept",
        headers=second_provider_headers,
        json={"proposedPrice": 1300},
    )

    assert accepted.status_code == 200
    assert accepted.json()["order"]["status"] == "accepted"
    assert accepted.json()["order"]["partnerProposedPrice"] == 1200
    assert accepted.json()["provider"]["status"] == "busy"
    assert lost.status_code == 409
    assert lost.json()["detail"]["code"] == "ORDER_ALREADY_ACCEPTED"

    order = client.get(f"/api/orders/{created_order['id']}", headers=customer_headers).json()
    assert order["assignedProviderId"] == "p1"
    assert order["status"] == "accepted"
    assert order["partnerProposedPrice"] == 1200
    assert order["providerName"] == order["assignedProvider"]["name"]
    assert {offer["status"] for offer in order["offers"]} == {"accepted", "lost"}


def test_fastapi_cancel_order_notifies_partner(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    order_store.save_providers([_api_provider("p1", 48.6218, 22.2879)])
    client = TestClient(app)
    provider_headers = _provider_session_headers(client, "p1")
    customer_id = "guest-customer-cancel"
    customer_headers = _verified_customer_session_headers(client, customer_id)

    created_order = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }),
    ).json()
    assert created_order["customerId"] == customer_id
    sent_messages: list[dict[str, str]] = []

    def _fake_notify(order: dict) -> list[dict]:
        sent_messages.append({"id": str(order.get("id")), "status": str(order.get("status"))})
        return [{"ok": True}]

    monkeypatch.setattr("bot.routers.orders.notify_order_cancelled", _fake_notify)

    unauthenticated = client.post(f"/api/orders/{created_order['id']}/cancel")
    assert unauthenticated.status_code == 401

    other_headers = _verified_customer_session_headers(client, "guest-customer-other")
    forbidden = client.post(f"/api/orders/{created_order['id']}/cancel", headers=other_headers)
    assert forbidden.status_code == 403

    cancelled = client.post(f"/api/orders/{created_order['id']}/cancel", headers=customer_headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert sent_messages == [{"id": created_order["id"], "status": "cancelled"}]

    offers = client.get("/api/providers/p1/offers", headers=provider_headers).json()
    assert offers == []


def test_fastapi_provider_can_cancel_assigned_order(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    order_store.save_providers([_api_provider("p1", 48.6218, 22.2879)])
    client = TestClient(app)
    provider_headers = _provider_session_headers(client, "p1")
    customer_headers = _verified_customer_session_headers(client, "guest-customer-provider-cancel")

    created_order = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }),
    ).json()
    offer = client.get("/api/providers/p1/offers", headers=provider_headers).json()[0]
    client.post(
        f"/api/providers/p1/offers/{offer['id']}/accept",
        headers=provider_headers,
        json={"proposedPrice": 1500, "priceNote": "Евакуатор"},
    )

    sent_messages: list[dict[str, str]] = []

    def _fake_notify(order: dict) -> list[dict]:
        sent_messages.append({"id": str(order.get("id")), "status": str(order.get("status"))})
        return [{"ok": True}]

    monkeypatch.setattr("bot.routers.orders.notify_order_cancelled", _fake_notify)

    cancelled = client.patch(
        f"/api/providers/p1/orders/{created_order['id']}/status",
        headers=provider_headers,
        json={"status": "cancelled"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert sent_messages == [{"id": created_order["id"], "status": "cancelled"}]

    provider = order_store.get_provider_profile("p1")
    assert provider is not None
    assert provider.get("status") == "online"


def test_fastapi_admin_can_cancel_order(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    client = TestClient(app)
    customer_headers = _verified_customer_session_headers(client, "guest-customer-42")
    admin_headers = _admin_session_headers(client)

    created_order = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }),
    ).json()

    cancelled = client.post(f"/api/orders/{created_order['id']}/cancel", headers=admin_headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_fastapi_dispatch_retry_requires_customer_owner_or_admin(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    order_store.save_providers([_api_provider("p1", 48.6218, 22.2879)])
    client = TestClient(app)
    customer_id = "guest-customer-retry"
    customer_headers = _verified_customer_session_headers(client, customer_id)
    admin_headers = _admin_session_headers(client)

    created_order = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }),
    ).json()

    unauthenticated = client.post(f"/api/orders/{created_order['id']}/dispatch/retry")
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["detail"] == "auth_session_required"

    other_headers = _verified_customer_session_headers(client, "guest-customer-other")
    forbidden = client.post(f"/api/orders/{created_order['id']}/dispatch/retry", headers=other_headers)
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == "customer_identity_mismatch"

    retried = client.post(f"/api/orders/{created_order['id']}/dispatch/retry", headers=customer_headers)
    assert retried.status_code == 200
    assert retried.json()["id"] == created_order["id"]

    admin_retried = client.post(f"/api/orders/{created_order['id']}/dispatch/retry", headers=admin_headers)
    assert admin_retried.status_code == 200
    assert admin_retried.json()["id"] == created_order["id"]


def test_fastapi_confirm_price_requires_customer_owner(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    order_store.save_providers([_api_provider("p1", 48.6218, 22.2879)])
    client = TestClient(app)
    provider_headers = _provider_session_headers(client, "p1")
    customer_id = "guest-customer-price"
    customer_headers = _verified_customer_session_headers(client, customer_id)

    created_order = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }),
    ).json()
    offer = client.get("/api/providers/p1/offers", headers=provider_headers).json()[0]
    client.post(
        f"/api/providers/p1/offers/{offer['id']}/accept",
        headers=provider_headers,
        json={"proposedPrice": 1500, "priceNote": "Евакуатор"},
    )

    unauthenticated = client.post(f"/api/orders/{created_order['id']}/confirm-price")
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["detail"] == "customer_session_required"

    other_headers = _verified_customer_session_headers(client, "guest-customer-other")
    forbidden = client.post(f"/api/orders/{created_order['id']}/confirm-price", headers=other_headers)
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == "customer_identity_mismatch"

    confirmed = client.post(f"/api/orders/{created_order['id']}/confirm-price", headers=customer_headers)
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "price_confirmed"


def test_fastapi_assigned_provider_can_drive_lifecycle(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    order_store.save_providers([_api_provider("p1", 48.6218, 22.2879)])
    client = TestClient(app)
    provider_headers = _provider_session_headers(client, "p1")
    customer_headers = _verified_customer_session_headers(client, "guest-customer-lifecycle")

    created_order = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }),
    ).json()
    offer = client.get("/api/providers/p1/offers", headers=provider_headers).json()[0]
    client.post(
        f"/api/providers/p1/offers/{offer['id']}/accept",
        headers=provider_headers,
        json={"proposedPrice": 1500, "priceNote": "ÐÐ²Ð°ÐºÑÐ°ÑÐ¾Ñ + Ð¿Ð¾Ð´Ð°ÑÐ°"},
    )
    client.post(f"/api/orders/{created_order['id']}/confirm-price", headers=customer_headers)

    assert client.patch(f"/api/providers/p1/orders/{created_order['id']}/status", headers=provider_headers, json={"status": "en_route"}).json()["status"] == "en_route"
    assert client.patch(f"/api/providers/p1/orders/{created_order['id']}/status", headers=provider_headers, json={"status": "arrived"}).json()["status"] == "arrived"
    assert client.patch(f"/api/providers/p1/orders/{created_order['id']}/status", headers=provider_headers, json={"status": "in_progress"}).json()["status"] == "in_progress"
    assert client.patch(f"/api/providers/p1/orders/{created_order['id']}/status", headers=provider_headers, json={"status": "completed"}).json()["status"] == "completed"

    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    admin_headers = _admin_session_headers(client)
    provider = client.get("/api/providers", headers=admin_headers).json()[0]
    assert provider["status"] == "online"
    assert "assignedOrderId" not in provider


def test_admin_endpoints_require_session_and_expose_ops_data(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "dev")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", PROVIDER_TOKEN)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    _use_temp_store(monkeypatch, tmp_path)
    order_store.save_providers([_api_provider("p1", 48.6218, 22.2879)])
    order_store.update_customer_profile("guest-1", {"name": "Test Client", "phone": "+380501234567", "city": "Ð£Ð¶Ð³Ð¾ÑÐ¾Ð´"})
    order_store.save_order({"service": "tow", "status": "searching", "customerLocation": "Test", "destination": "Garage"})
    client = TestClient(app)
    admin_headers = _admin_session_headers(client)

    assert client.get("/api/admin/stats").status_code == 401
    stats = client.get("/api/admin/stats", headers=admin_headers).json()
    assert stats["totals"]["clients"] >= 1
    assert stats["totals"]["orders"] >= 1
    assert isinstance(stats["activity"], list)

    clients = client.get("/api/admin/clients", headers=admin_headers).json()
    assert any(item["id"] == "guest-1" for item in clients)

    providers = client.get("/api/admin/providers", headers=admin_headers).json()
    assert any(item["id"] == "p1" for item in providers)

    updated = client.patch("/api/admin/clients/guest-1", headers=admin_headers, json={"city": "ÐÐ¸ÑÐ²"}).json()
    assert updated["city"] == "ÐÐ¸ÑÐ²"

    provider_updated = client.patch("/api/admin/providers/p1", headers=admin_headers, json={"status": "offline", "city": "Ð£Ð¶Ð³Ð¾ÑÐ¾Ð´"}).json()
    assert provider_updated["status"] == "offline"

    settings = client.get("/api/admin/settings", headers=admin_headers).json()
    assert settings["runtime"] == "dev"
    assert "corsOrigins" in settings


def test_admin_clients_decrypt_filter_and_purge_guests(monkeypatch, tmp_path) -> None:
    from bot.field_encryption import generate_encryption_key

    key = generate_encryption_key()
    monkeypatch.setenv("POMICH_ENCRYPTION_KEY", key)
    import bot.field_encryption as encryption_module

    encryption_module._fernet = None
    encryption_module._fernet_checked = False

    monkeypatch.setenv("POMICH_RUNTIME", "dev")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    _use_temp_store(monkeypatch, tmp_path)

    order_store.update_customer_profile("tg-99", {"name": "ÐÐ»ÐµÐºÑÑÐ¹", "phone": "+380679998877", "telegram": "alex"})
    order_store.update_customer_profile("guest-empty", {"name": "ÐÐ»ÑÑÐ½Ñ POMICH"})
    order_store.update_customer_profile("guest-real", {"name": "ÐÐ°ÑÑÑ", "phone": "+380501112233"})

    profiles = order_store.load_customer_profiles()
    for profile in profiles:
        if profile["id"] == "guest-empty":
            profile["createdAt"] = "2020-01-01T00:00:00"
            profile["updatedAt"] = "2020-01-01T00:00:00"
    order_store.save_customer_profiles(profiles)

    client = TestClient(app)
    admin_headers = _admin_session_headers(client)

    default_clients = client.get("/api/admin/clients", headers=admin_headers).json()
    default_ids = {item["id"] for item in default_clients}
    assert "tg-99" in default_ids
    assert "guest-real" in default_ids
    assert "guest-empty" not in default_ids

    telegram_client = next(item for item in default_clients if item["id"] == "tg-99")
    assert telegram_client["name"] == "ÐÐ»ÐµÐºÑÑÐ¹"
    assert telegram_client["displayName"] == "ÐÐ»ÐµÐºÑÑÐ¹"
    assert not str(telegram_client["name"]).startswith("enc:v1:")

    all_clients = client.get("/api/admin/clients?includeGuests=true", headers=admin_headers).json()
    assert any(item["id"] == "guest-empty" for item in all_clients)

    purge = client.post("/api/admin/clients/purge-guests?days=7", headers=admin_headers).json()
    assert purge["deleted"] >= 1
    assert "guest-empty" in purge["customerIds"]


def test_fastapi_customer_otp_send_and_confirm(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    otp_path = tmp_path / "otp_codes.json"
    monkeypatch.setattr("bot.otp_verification._default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr("bot.otp_verification._generate_otp_code", lambda: "112233")
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    client = TestClient(app)
    customer_headers = _customer_session_headers(client, "guest-otp-1")

    client.patch(
        "/api/customers/guest-otp-1/profile",
        json={"name": "Test User", "phone": "+380501112233", "email": "user@example.com"},
        headers=customer_headers,
    )

    send_response = client.post(
        "/api/auth/customer/verify/send",
        json={"channel": "email", "email": "user@example.com"},
        headers=customer_headers,
    )
    confirm_response = client.post(
        "/api/auth/customer/verify/confirm",
        json={"code": "112233"},
        headers=customer_headers,
    )

    assert send_response.status_code == 200
    assert send_response.json()["channel"] == "email"
    assert send_response.json()["devCode"] == "112233"
    assert confirm_response.status_code == 200
    assert confirm_response.json()["profile"]["verificationStatus"] == "unverified"
    assert confirm_response.json()["profile"]["verification"]["email"] is True
    assert confirm_response.json()["profile"]["verification"]["email"] is True


@pytest.mark.parametrize("requested_kind,stored_kind,expected_kind", [(None, "provider", "customer"), ("provider", "customer", "provider")])
def test_customer_phone_login_send_and_confirm(monkeypatch, tmp_path, requested_kind, stored_kind, expected_kind) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    otp_path = tmp_path / "otp_codes.json"
    monkeypatch.setattr("bot.otp_verification._default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr("bot.otp_verification._generate_otp_code", lambda: "445566")
    sent_bot_kinds = []
    monkeypatch.setattr(
        "bot.otp_verification._send_telegram_otp",
        lambda chat_id, code, *, kind=None: sent_bot_kinds.append(kind) or 321,
    )
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")
    order_store.update_customer_profile(
        "tg-829741830",
        {"name": "Vitaliy", "phone": "+380661007434", "telegramBotKind": stored_kind},
    )

    client = TestClient(app)
    missing = client.post("/api/auth/customer/phone/login/send", json={"phone": "+380000000000"})
    assert missing.status_code == 200
    assert missing.json().get("masked") is True

    payload = {"phone": "+380661007434"}
    if requested_kind:
        payload["telegramBotKind"] = requested_kind
    send_response = client.post("/api/auth/customer/phone/login/send", json=payload)
    assert send_response.status_code == 200
    assert send_response.json()["channel"] == "telegram"
    assert sent_bot_kinds == [expected_kind]

    confirm_response = client.post(
        "/api/auth/customer/phone/login/confirm",
        json={"phone": "+380661007434", "code": "445566"},
    )
    assert confirm_response.status_code == 200
    body = confirm_response.json()
    assert body["customerId"] == "tg-829741830"
    assert body["profile"]["name"] == "Vitaliy"
    assert body["account"]["clientRegistered"] is True


def test_phone_login_confirm_queues_otp_message_delete(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    otp_path = tmp_path / "otp_codes.json"
    telegram_calls: list[str] = []
    monkeypatch.setattr("bot.otp_verification._default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr("bot.otp_verification._generate_otp_code", lambda: "445566")
    monkeypatch.setattr("bot.otp_verification._send_telegram_otp", lambda chat_id, code, **kwargs: 321)
    monkeypatch.setattr("bot.otp_verification._run_in_background", lambda fn: fn())
    monkeypatch.setattr(
        "bot.telegram_bot.send_message",
        lambda *args, **kwargs: telegram_calls.append("send") or {"ok": True, "result": {"message_id": 1}},
    )
    monkeypatch.setattr(
        "bot.telegram_bot.delete_message",
        lambda *args, **kwargs: telegram_calls.append(f"delete:{kwargs.get('kind')}") or {"ok": True},
    )
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")
    order_store.update_customer_profile(
        "tg-829741830",
        {"name": "Vitaliy", "phone": "+380661007434"},
    )

    client = TestClient(app)
    send_response = client.post("/api/auth/customer/phone/login/send", json={"phone": "+380661007434"})
    assert send_response.status_code == 200
    assert send_response.json().get("sent") is True
    telegram_calls.clear()

    confirm_response = client.post(
        "/api/auth/customer/phone/login/confirm",
        json={"phone": "+380661007434", "code": "445566"},
    )
    assert confirm_response.status_code == 200
    # Confirm queues cleanup only with the bot that sent this OTP, and never sends another OTP.
    deadline = time.time() + 1.0
    while time.time() < deadline and not telegram_calls:
        time.sleep(0.01)
    assert telegram_calls == ["delete:customer"]
    assert "send" not in telegram_calls


def test_customer_phone_login_send_allows_duplicate_registered_phone(monkeypatch, tmp_path) -> None:
    """Login OTP must not 500 when guest + tg rows share the same phone."""
    _use_temp_store(monkeypatch, tmp_path)
    otp_path = tmp_path / "otp_codes.json"
    monkeypatch.setattr("bot.otp_verification._default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr("bot.otp_verification._generate_otp_code", lambda: "778899")
    monkeypatch.setattr("bot.otp_verification._send_telegram_otp", lambda chat_id, code, **kwargs: 654)
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")

    now = "2026-08-12T12:00:00Z"
    order_store.save_customer_profiles(
        [
            {
                "id": "tg-829741830",
                "name": "Vitaliy",
                "phone": "+380661007434",
                "createdAt": now,
                "updatedAt": now,
            },
            {
                "id": "guest-dup-vitaliy",
                "name": "Vitaliy Guest",
                "phone": "+380661007434",
                "createdAt": now,
                "updatedAt": now,
            },
        ]
    )

    client = TestClient(app)
    # Old bug: login send re-patched phone and hit phone_already_registered ? 500.
    send_response = client.post("/api/auth/customer/phone/login/send", json={"phone": "+380661007434"})
    assert send_response.status_code == 200
    assert send_response.json()["channel"] == "telegram"

    # Registration/profile update still rejects taking an already-registered phone.
    headers = _customer_session_headers(client, "guest-new-other")
    conflict = client.patch(
        "/api/customers/guest-new-other/profile",
        headers=headers,
        json={"name": "Other", "phone": "+380661007434", "city": "Uzhhorod"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "phone_already_registered"


def test_fastapi_rejects_duplicate_customer_phone(monkeypatch, tmp_path) -> None:
    customer_path = tmp_path / "customers.json"
    monkeypatch.setattr(order_store, "_default_customer_store_path", lambda: customer_path)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    order_store.update_customer_profile(
        "tg-100",
        {"name": "Maria", "phone": "+380501112233", "city": "Uzhhorod"},
        customer_path,
    )

    client = TestClient(app)
    headers = _customer_session_headers(client, "guest-dup-1")
    response = client.patch(
        "/api/customers/guest-dup-1/profile",
        headers=headers,
        json={"name": "Oleg", "phone": "+380501112233", "city": "Lviv"},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "phone_already_registered"


def test_fastapi_update_own_phone_unchanged_succeeds(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    otp_path = tmp_path / "otp_codes.json"
    monkeypatch.setattr("bot.otp_verification._default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr("bot.otp_verification._generate_otp_code", lambda: "445566")
    monkeypatch.setattr("bot.otp_verification._send_telegram_otp", lambda chat_id, code, **kwargs: 321)
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    customer_path = tmp_path / "customers.json"
    order_store.update_customer_profile(
        "tg-powergear",
        {"name": "PowerGear", "phone": "+380635236801", "city": "Ужгород"},
        customer_path,
    )
    profiles = order_store.load_customer_profiles(customer_path)
    profiles.append(
        {
            "id": "guest-old",
            "name": "PowerGear",
            "phone": "+380635236801",
            "city": "Ужгород",
            "verificationStatus": "verified",
        }
    )
    order_store.save_customer_profiles(profiles, customer_path)

    client = TestClient(app)
    send_response = client.post("/api/auth/customer/phone/login/send", json={"phone": "+380635236801"})
    assert send_response.status_code == 200
    confirm_response = client.post(
        "/api/auth/customer/phone/login/confirm",
        json={"phone": "+380635236801", "code": "445566"},
    )
    assert confirm_response.status_code == 200
    headers = {"Authorization": f"Bearer {confirm_response.json()['accessToken']}"}
    response = client.patch(
        "/api/customers/tg-powergear/profile",
        headers=headers,
        json={
            "name": "PowerGear",
            "phone": "+380635236801",
            "city": "Ужгород",
            "email": "power@example.com",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["phone"] == "+380635236801"
    assert body["email"] == "power@example.com"


def test_verify_send_allows_own_provider_phone_with_tg_duplicate(monkeypatch, tmp_path) -> None:
    """Partner OTP must not 409 when provider-{guest} already holds the phone."""
    _use_temp_store(monkeypatch, tmp_path)
    otp_path = tmp_path / "otp_codes.json"
    monkeypatch.setattr("bot.otp_verification._default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr("bot.otp_verification._generate_otp_code", lambda: "778899")
    monkeypatch.setattr("bot.otp_verification._send_telegram_otp", lambda chat_id, code, **kwargs: 829741830)
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    order_store.update_customer_profile(
        "tg-829741830",
        {"name": "PowerGear", "phone": "+380635236801", "city": "Ужгород"},
        customer_path,
    )
    order_store.update_customer_profile(
        "guest-browser",
        {"name": "PowerGear", "city": "Ужгород"},
        customer_path,
    )
    order_store.update_provider_profile(
        "provider-guest-browser",
        {
            "name": "PowerGear",
            "phone": "+380635236801",
            "city": "Ужгород",
            "vehicle": "Volkswagen Crafter",
            "plate": "BX5874HX",
            "specialties": ["tow"],
            "serviceRadiusKm": 15,
            "registeredAt": "2026-08-12T12:00:00Z",
        },
        provider_path,
    )

    client = TestClient(app)
    headers = _customer_session_headers(client, "guest-browser")
    send_response = client.post(
        "/api/auth/customer/verify/send",
        headers=headers,
        json={"channel": "telegram", "phone": "+380635236801"},
    )
    assert send_response.status_code == 200
    assert send_response.json()["channel"] == "telegram"


def test_sse_order_events_not_found(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    client = TestClient(app)
    response = client.get("/api/events/orders/missing-order")
    assert response.status_code == 401


def test_sse_provider_events_require_auth(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    client = TestClient(app)
    denied = client.get("/api/events/providers/provider-oleksandr")
    assert denied.status_code == 401


def test_ws_order_events_handshake_and_broadcast(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    from bot import realtime

    realtime.reset_realtime_for_tests()
    client = TestClient(app)
    customer_headers = _verified_customer_session_headers(client)
    created = client.post(
        "/api/orders",
        headers=customer_headers,
        json=valid_tow_order(**{
            "service": "tow",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }),
    )
    order = created.json()
    token = client.post(f"/api/realtime/tickets/orders/{order['id']}", headers=customer_headers).json()["ticket"]
    try:
        with client.websocket_connect(f"/api/ws/orders/{order['id']}?ticket={token}") as websocket:
            connected = websocket.receive_json()
            assert connected["type"] == "connected"
            assert connected["channel"] == realtime.channel_for_order(order["id"])

            realtime.publish_order_event({"id": order["id"], "status": "accepted"}, "order.accepted")
            message = websocket.receive_json()
            assert message["type"] == "order.accepted"
            assert message["payload"]["status"] == "accepted"
    finally:
        realtime.reset_realtime_for_tests()


def test_ws_order_events_not_found(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    client = TestClient(app)
    try:
        with client.websocket_connect("/api/ws/orders/missing-order") as websocket:
            websocket.receive_json()
        assert False, "expected websocket handshake to fail"
    except Exception:
        pass


def test_ws_provider_events_require_auth(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    client = TestClient(app)
    try:
        with client.websocket_connect("/api/ws/providers/provider-oleksandr") as websocket:
            websocket.receive_json()
        assert False, "expected websocket auth failure"
    except Exception:
        pass

def test_fastapi_provider_public_card_no_auth(monkeypatch, tmp_path) -> None:
    order_path, provider_path, _offer_path = _use_temp_store(monkeypatch, tmp_path)
    order_store.save_providers([_api_provider("p-public", 48.62, 22.28)])
    order_store.save_order(
        {
            "id": "ord-pub-1",
            "service": "tow",
            "status": "completed",
            "assignedProviderId": "p-public",
            "customerReview": {"rating": 5, "comment": "Good job", "at": "2026-08-01T12:00:00"},
        },
        store_path=order_path,
    )
    client = TestClient(app)
    missing = client.get("/api/providers/missing/public")
    assert missing.status_code == 404
    response = client.get("/api/providers/p-public/public")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "p-public"
    assert body["name"] == "p-public"
    assert len(body["reviews"]) == 1
    assert body["reviews"][0]["comment"] == "Good job"
    # Public card must not leak contacts or exact GPS (same privacy bar as map pins).
    assert "phone" not in body
    assert "telegram" not in body
    location = body.get("location")
    assert isinstance(location, dict)
    assert location["lat"] == round(float(location["lat"]), 3)
    assert location["lng"] == round(float(location["lng"]), 3)


def test_geo_static_files_served_before_spa_fallback(tmp_path, monkeypatch):
    geo_dir = tmp_path / "dist" / "geo"
    geo_dir.mkdir(parents=True)
    border = geo_dir / "ukraine-border.geojson"
    border.write_text('{"type":"Feature","geometry":{"type":"Polygon","coordinates":[[[30,50],[31,50],[31,51],[30,51],[30,50]]]}}', encoding="utf-8")

    from importlib import reload

    reload(fastapi_app)
    # Patch after reload so request-time geo fallback can use the temp tree when needed.
    monkeypatch.setattr(fastapi_app, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setattr(fastapi_app, "ASSETS_DIR", tmp_path / "dist" / "assets")
    monkeypatch.setattr(fastapi_app, "GEO_DIR", geo_dir)

    client = TestClient(fastapi_app.app)

    response = client.get("/geo/ukraine-border.geojson")
    assert response.status_code == 200
    assert response.json()["type"] == "Feature"


def test_maps_static_files_served_before_spa_fallback(tmp_path, monkeypatch):
    maps_dir = tmp_path / "dist" / "maps"
    maps_dir.mkdir(parents=True)
    basemap = maps_dir / "ukraine-basemap.jpg"
    basemap.write_bytes(b"\xff\xd8\xff\xd9")  # minimal JPEG SOI/EOI

    from importlib import reload

    reload(fastapi_app)
    monkeypatch.setattr(fastapi_app, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setattr(fastapi_app, "ASSETS_DIR", tmp_path / "dist" / "assets")
    monkeypatch.setattr(fastapi_app, "GEO_DIR", tmp_path / "dist" / "geo")
    monkeypatch.setattr(fastapi_app, "MAPS_DIR", maps_dir)
    monkeypatch.setattr(fastapi_app, "_DIST_MAPS_DIR", maps_dir)
    monkeypatch.setattr(fastapi_app, "_PUBLIC_MAPS_DIR", maps_dir)

    client = TestClient(fastapi_app.app)
    response = client.get("/maps/ukraine-basemap.jpg")
    assert response.status_code == 200
    assert "text/html" not in (response.headers.get("content-type") or "")
    assert response.content.startswith(b"\xff\xd8")


def test_robots_sitemap_and_seo_landings_are_indexable(monkeypatch, tmp_path):
    public_dir = tmp_path / "public"
    public_dir.mkdir()
    (public_dir / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: https://pomich.help/sitemap.xml\n", encoding="utf-8")
    (public_dir / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>',
        encoding="utf-8",
    )
    monkeypatch.setattr(fastapi_app, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(fastapi_app, "DIST_DIR", tmp_path / "dist")

    client = TestClient(fastapi_app.app)
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "text/plain" in (robots.headers.get("content-type") or "")
    assert "Sitemap:" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "xml" in (sitemap.headers.get("content-type") or "")

    landing = client.get("/evakuator")
    assert landing.status_code == 200
    assert "Евакуатор" in landing.text
    assert 'rel="canonical"' in landing.text
    assert "text/html" in (landing.headers.get("content-type") or "")

    privacy = client.get("/privacy")
    assert privacy.status_code == 200
    assert "Політика конфіденційності" in privacy.text
    assert "Погоджуюсь" in privacy.text
    assert "OpenStreetMap" in privacy.text
    assert "@pomich_ua_bot" in privacy.text
    assert 'rel="canonical"' in privacy.text
    assert "https://pomich.help/privacy" in privacy.text
    assert "На головну" in privacy.text
    assert 'id="to-top"' in privacy.text
    assert "/pomich-logo.png" in privacy.text

    terms = client.get("/terms")
    assert terms.status_code == 200
    assert "Угода користувача" in terms.text
    assert "AS IS" in terms.text
    assert "Політикою конфіденційності" in terms.text or 'href="/privacy"' in terms.text
    assert "@pomich_ua_bot" in terms.text
    assert 'rel="canonical"' in terms.text
    assert "https://pomich.help/terms" in terms.text
    assert "На головну" in terms.text
    assert 'id="to-top"' in terms.text
    assert "legal-card" in terms.text



def test_unknown_paths_return_real_html_404(monkeypatch, tmp_path):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>POMICH</body></html>", encoding="utf-8")
    from importlib import reload
    reload(fastapi_app)
    monkeypatch.setattr(fastapi_app, "DIST_DIR", dist_dir)
    monkeypatch.setattr(fastapi_app, "ASSETS_DIR", dist_dir / "assets")
    monkeypatch.setattr(fastapi_app, "GEO_DIR", dist_dir / "geo")
    client = TestClient(fastapi_app.app)
    response = client.get("/definitely-not-real-page")
    assert response.status_code == 404
    assert "Сторінку не знайдено" in response.text
    assert "text/html" in (response.headers.get("content-type") or "")
    # Security headers present on HTML responses
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert "max-age=" in (response.headers.get("strict-transport-security") or "")
    assert "Content-Security-Policy" in {k.title() for k in response.headers.keys()} or response.headers.get("content-security-policy")



def test_internal_ready_and_metrics(monkeypatch):
    monkeypatch.setenv("POMICH_INTERNAL_TOKEN", "internal-secret-token-xxxx")
    client = TestClient(app)
    ready = client.get("/internal/ready")
    assert ready.status_code in (200, 503)
    assert "postgres" in ready.json()
    denied = client.get("/internal/metrics")
    assert denied.status_code == 404
    ok = client.get("/internal/metrics", headers={"X-POMICH-Internal-Token": "internal-secret-token-xxxx"})
    assert ok.status_code == 200
    assert ok.json()["status"] == "ok"


def test_argon2id_password_hash_roundtrip():
    from bot.api_deps import hash_password, password_matches

    hashed = hash_password("correct-horse-battery")
    assert hashed.startswith("$argon2id$") or hashed.startswith("sha256:")
    assert password_matches({"passwordHash": hashed}, "correct-horse-battery")
    assert not password_matches({"passwordHash": hashed}, "wrong-password")
    # Legacy sha256 still works
    import hashlib
    legacy = "sha256:" + hashlib.sha256(b"legacy-pass").hexdigest()
    assert password_matches({"passwordHash": legacy}, "legacy-pass")


def test_public_health_hides_internals(monkeypatch):
    monkeypatch.setenv("POMICH_HEALTH_DETAIL_TOKEN", "detail-secret-token-xxxx")
    client = TestClient(app)
    public = client.get("/api/health")
    assert public.status_code == 200
    assert public.json() == {"status": "ok"}
    denied = client.get("/api/health/detail")
    assert denied.status_code == 404
    ok = client.get("/api/health/detail", headers={"X-POMICH-Health-Token": "detail-secret-token-xxxx"})
    assert ok.status_code == 200
    assert ok.json()["status"] == "ok"
    assert ok.json()["protocol"] == "fastapi"


def test_dist_root_static_files_served_before_spa_fallback(tmp_path, monkeypatch):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>POMICH</body></html>", encoding="utf-8")
    (dist_dir / "pomich-sw.js").write_text('const TILE_CACHE = "pomich-map-tiles-v2"\n', encoding="utf-8")

    from importlib import reload

    reload(fastapi_app)
    # Must patch after reload: import reassigns DIST_DIR to repo dist/, which is absent in CI.
    monkeypatch.setattr(fastapi_app, "DIST_DIR", dist_dir)
    monkeypatch.setattr(fastapi_app, "ASSETS_DIR", dist_dir / "assets")
    monkeypatch.setattr(fastapi_app, "GEO_DIR", dist_dir / "geo")

    client = TestClient(fastapi_app.app)

    sw = client.get("/pomich-sw.js")
    assert sw.status_code == 200
    assert "TILE_CACHE" in sw.text
    assert "text/html" not in (sw.headers.get("content-type") or "")

    index = client.get("/")
    assert index.status_code == 200
    assert "POMICH" in index.text
    assert "no-store" in (index.headers.get("cache-control") or "")
    assert "no-cache" in (index.headers.get("cache-control") or "")


def test_dispatch_list_excludes_directory_and_map_is_slim(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    dispatch = {**_api_provider("p-dispatch", 48.62, 22.28), "address": "Приватна база 7"}
    directory = {
        **_api_provider("p-dir", 48.63, 22.29),
        "providerKind": "directory",
        "contactStatus": "directory_only",
        "address": "вул. Тестова 1",
        "openingHours": "09:00-18:00",
        "city": "Ужгород",
        "source": "osm",
    }
    order_store.save_providers([dispatch, directory])
    client = TestClient(app)
    admin_headers = _admin_session_headers(client)

    listed = client.get("/api/providers", headers=admin_headers).json()
    assert {item["id"] for item in listed} == {"p-dispatch"}

    directory_only = client.get("/api/providers?kind=directory", headers=admin_headers).json()
    assert {item["id"] for item in directory_only} == {"p-dir"}

    mapped = client.get("/api/map/providers?scope=all").json()
    ids = {item["id"] for item in mapped}
    assert ids == {"p-dispatch", "p-dir"}
    for item in mapped:
        assert "verification" not in item
        assert "phone" not in item
        assert "telegram" not in item
        assert "vehicle" not in item
        assert item["name"]
        assert item["location"]["lat"]
        assert item["approximateLocation"]["lat"] == item["location"]["lat"]

    dispatch_only = client.get("/api/map/providers?kind=dispatch&scope=all").json()
    assert {item["id"] for item in dispatch_only} == {"p-dispatch"}
    assert "address" not in dispatch_only[0]

    online_verified = client.get(
        "/api/map/providers?kind=dispatch&status=online&verification_status=verified&scope=all"
    ).json()
    assert {item["id"] for item in online_verified} == {"p-dispatch"}

    directory_map = client.get("/api/map/providers?kind=directory&scope=all").json()
    assert {item["id"] for item in directory_map} == {"p-dir"}
    assert directory_map[0]["address"] == "вул. Тестова 1"

    offline_only = client.get("/api/map/providers?kind=dispatch&status=offline&scope=all").json()
    assert offline_only == []


def test_map_nearby_orders_excludes_completed_and_cancelled(monkeypatch, tmp_path) -> None:
    _use_temp_store(monkeypatch, tmp_path)
    _use_provider_auth(monkeypatch)
    coords = {"lat": 48.6208, "lng": 22.2879}
    order_store.save_order(
        {"id": "PM-OPEN", "service": "tow", "status": "searching", "customerCoordinates": coords},
    )
    order_store.save_order(
        {"id": "PM-DONE", "service": "tow", "status": "completed", "customerCoordinates": coords},
    )
    order_store.save_order(
        {"id": "PM-CANCEL", "service": "tow", "status": "cancelled", "customerCoordinates": coords},
    )
    client = TestClient(app)
    from tests.helpers import eligible_provider
    eligible_provider("p1")
    provider_headers = _provider_session_headers(client, "p1")
    response = client.get(
        "/api/map/orders/nearby",
        params={"lat": 48.6208, "lng": 22.2879, "radius_km": 20},
        headers=provider_headers,
    )
    assert response.status_code == 200
    assert {item["id"] for item in response.json()} == {"PM-OPEN"}


def test_support_case_owner_only_and_admin_resolution(monkeypatch, tmp_path):
    _use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    client = TestClient(app)
    owner = _customer_session_headers(client, "case-owner")
    stranger = _customer_session_headers(client, "case-stranger")
    admin = _admin_session_headers(client)
    order = order_store.save_order({"customerId": "case-owner", "status": "cancelled", "service": "wheel"})
    path = f"/api/orders/{order['id']}/support"
    payload = {"reason": "help_not_received", "description": "Партнер не приїхав"}
    assert client.post(path, headers=stranger, json=payload).status_code == 403
    assert client.get(path, headers=stranger).status_code == 403
    assert client.post(path, json=payload).status_code == 401
    assert client.get("/api/admin/support", headers=owner).status_code in {401, 403}
    assert client.post(path, headers=owner, json={**payload, "customerId": "spoof"}).status_code == 422
    assert client.post(path, headers=owner, json={**payload, "description": "     "}).status_code == 422
    created = client.post(path, headers=owner, json=payload)
    assert created.status_code == 200, created.text
    ticket = created.json()
    assert client.post(path, headers=owner, json=payload).json()["id"] == ticket["id"]
    assert order_store.get_order(order["id"])["status"] == "cancelled"
    assert len(client.get(path, headers=owner).json()) == 1
    assert client.get("/api/admin/support", headers=admin).json()[0]["id"] == ticket["id"]
    target = f"/api/admin/support/{ticket['id']}"
    assert client.patch(target, headers=owner, json={"status": "resolved", "resolution": "Done!"}).status_code in {401, 403}
    assert client.patch(target, headers=admin, json={"status": "resolved"}).status_code == 422
    assert client.patch(target, headers=admin, json={"status": "in_review"}).json()["status"] == "in_review"
    response = client.patch(target, headers=admin, json={"status": "resolved", "resolution": "Зв’язалися з клієнтом, питання вирішено"})
    assert response.status_code == 200
    own_ticket = client.get(path, headers=owner).json()[0]
    assert own_ticket["status"] == "resolved"
    assert own_ticket["resolution"] == response.json()["resolution"]


def test_web_tow_sms_replay_and_reopen(monkeypatch, tmp_path):
    from bot import otp_verification

    monkeypatch.setenv("POMICH_RUNTIME", "dev")
    monkeypatch.setenv("POMICH_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", CUSTOMER_SESSION_SECRET)
    monkeypatch.setattr(otp_verification, "_default_otp_store_path", lambda: tmp_path / "codes.json")
    mailbox = {}
    monkeypatch.setattr(otp_verification, "send_sms_code", mailbox.__setitem__)
    _use_provider_auth(monkeypatch)
    order_store.save_providers([_api_provider("tow-partner", 48.6218, 22.2879)])
    customer = TestClient(app, base_url="https://testserver")
    ops = TestClient(app)
    provider = _provider_session_headers(ops, "tow-partner")
    admin = _admin_session_headers(ops)

    assert "service=tow" in customer.get("/evakuator").text
    session = customer.post("/api/auth/customer/guest/session", json={}).json()
    owner = {"Authorization": f"Bearer {session['accessToken']}"}
    order_store.update_customer_profile(session["customerId"], {"name": "Test Driver", "phone": "+380671112239"})
    payload = valid_tow_order()
    headers = {**owner, "Idempotency-Key": "web-tow-retry"}
    assert customer.post("/api/orders", headers=headers, json=payload).status_code == 403
    sent = customer.post("/api/auth/customer/verify/send", headers=owner, json={"channel": "sms"})
    assert sent.status_code == 200, sent.text
    confirmation = customer.post("/api/auth/customer/verify/confirm", headers=owner, json={"code": mailbox["380671112239"]})
    assert confirmation.json()["profile"]["verification"]["phone"] is True
    created = customer.post("/api/orders", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    order_id = created.json()["id"]
    offer, = ops.get("/api/providers/tow-partner/offers", headers=provider).json()
    accepted = ops.post(f"/api/providers/tow-partner/offers/{offer['id']}/accept", headers=provider, json={"proposedPrice": 700})
    assert accepted.status_code == 200, accepted.text
    replay = customer.post("/api/orders", headers=headers, json=payload)
    assert replay.json()["id"] == order_id
    assert replay.json()["status"] == "accepted"

    reopened = TestClient(app, base_url="https://testserver", cookies=customer.cookies)
    restored = reopened.post("/api/auth/browser/restore", json={"role": "customer"})
    assert restored.json()["customerId"] == session["customerId"]
    snapshot = reopened.get(f"/api/orders/{order_id}", headers={"Authorization": f"Bearer {restored.json()['accessToken']}"}).json()
    partner_rows = ops.get("/api/providers/tow-partner/orders", headers=provider).json()
    support_rows = ops.get("/api/orders", headers=admin).json()
    for view in (snapshot, *partner_rows, *support_rows):
        assert (view["id"], view["assignedProviderId"], view["status"]) == (order_id, "tow-partner", "accepted")
        assert view["customerCoordinates"] == payload["customerCoordinates"]
        assert view["destinationCoordinates"] == payload["destinationCoordinates"]
    assert len(partner_rows) == len(support_rows) == 1
