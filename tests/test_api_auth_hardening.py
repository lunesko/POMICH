"""API auth hardening: order IDOR, nearby pins, webhooks."""

from __future__ import annotations

from fastapi.testclient import TestClient

from bot.fastapi_app import app
from bot.order_store import save_order
from tests.helpers import use_temp_store, verified_customer, valid_tow_order


def test_read_order_requires_participant(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "test-customer-secret-xxxxxxxx")
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "test-provider-secret-xxxxxxxx")
    client = TestClient(app)

    guest = client.post("/api/auth/customer/guest/session", json={}).json()
    order = save_order(
        {
            "service": "tow",
            "status": "searching",
            "customerId": guest["customerId"],
            "customerCoordinates": {"lat": 48.62, "lng": 22.28},
        }
    )

    assert client.get(f"/api/orders/{order['id']}").status_code == 401
    assert client.get("/api/orders/PM-DOES-NOT-EXIST").status_code == 401
    other = client.post("/api/auth/customer/guest/session", json={}).json()
    forbidden = client.get(
        f"/api/orders/{order['id']}",
        headers={"Authorization": f"Bearer {other['accessToken']}"},
    )
    assert forbidden.status_code == 403
    allowed = client.get(
        f"/api/orders/{order['id']}",
        headers={"Authorization": f"Bearer {guest['accessToken']}"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["id"] == order["id"]


def test_create_order_requires_session(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "test-customer-secret-xxxxxxxx")
    client = TestClient(app)
    bare = client.post(
        "/api/orders",
        json=valid_tow_order(),
    )
    assert bare.status_code == 401
    guest = client.post("/api/auth/customer/guest/session", json={}).json()
    verified_customer(guest["customerId"])
    created = client.post(
        "/api/orders",
        headers={"Authorization": f"Bearer {guest['accessToken']}"},
        json=valid_tow_order(),
    )
    assert created.status_code == 201


def test_nearby_orders_require_provider_session(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "test-provider-secret-xxxxxxxx")
    client = TestClient(app)
    from bot.order_store import update_provider_profile

    update_provider_profile("p1", {"name": "p1", "status": "offline", "specialties": ["tow"]})
    from tests.helpers import eligible_provider
    save_order(
        {
            "id": "PM-OPEN",
            "service": "tow",
            "status": "searching",
            "customerCoordinates": {"lat": 48.6208, "lng": 22.2879},
        }
    )
    assert (
        client.get("/api/map/orders/nearby", params={"lat": 48.6208, "lng": 22.2879, "radius_km": 20}).status_code
        == 401
    )
    session = client.post(
        "/api/auth/provider/session",
        headers={"X-POMICH-Provider-Token": "test-provider-secret-xxxxxxxx"},
        json={"providerId": "p1"},
    ).json()
    incomplete = client.get(
        "/api/map/orders/nearby",
        params={"lat": 48.6208, "lng": 22.2879, "radius_km": 20},
        headers={"Authorization": f"Bearer {session['accessToken']}"},
    )
    assert incomplete.status_code == 403  # live pins only for registered, verified partners
    eligible_provider("p1")
    response = client.get(
        "/api/map/orders/nearby",
        params={"lat": 48.6208, "lng": 22.2879, "radius_km": 20},
        headers={"Authorization": f"Bearer {session['accessToken']}"},
    )
    assert response.status_code == 200
    assert {item["id"] for item in response.json()} == {"PM-OPEN"}


def test_telegram_webhook_requires_secret_in_production(monkeypatch) -> None:
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:ABC")
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_CUSTOMER_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(
        "bot.routers.telegram.handle_update",
        lambda payload, bot_kind="customer": {"handled": True, "chatId": "1", "botKind": bot_kind},
    )
    client = TestClient(app)
    response = client.post("/api/telegram/webhook", json={"update_id": 1, "message": {"chat": {"id": 1}, "text": "/start"}})
    assert response.status_code == 503

    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "webhook-secret-value")
    denied = client.post("/api/telegram/webhook", json={"update_id": 1, "message": {"chat": {"id": 1}, "text": "/start"}})
    assert denied.status_code == 401
    ok = client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "webhook-secret-value"},
        json={"update_id": 1, "message": {"chat": {"id": 1}, "text": "/start"}},
    )
    assert ok.status_code == 200
    assert ok.json()["ok"] is True


def test_guest_session_ignores_client_chosen_unknown_id_and_body(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "test-customer-secret-xxxxxxxx")
    client = TestClient(app)

    created = client.post(
        "/api/auth/customer/guest/session",
        json={"customerId": "guest-attacker-chosen", "linkedProviderId": "provider-victim", "name": "Hijack"},
    )
    assert created.status_code == 200
    body = created.json()
    assert body["customerId"] != "guest-attacker-chosen"
    assert body["customerId"].startswith("guest-")
    assert body["profile"].get("linkedProviderId") in ("", None)
    assert body["profile"].get("name") != "Hijack"

    rejected = client.post("/api/auth/customer/guest/session", json={"customerId": "customer-web"})
    assert rejected.status_code == 400

    # Knowing a persisted guest id must not authenticate its owner.
    guest_id = body["customerId"]
    restored = client.post("/api/auth/customer/guest/session", json={"customerId": guest_id})
    assert restored.status_code == 200
    assert restored.json()["customerId"] != guest_id


def test_provider_bootstrap_requires_existing_provider(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "test-provider-secret-xxxxxxxx")
    client = TestClient(app)
    denied = client.post(
        "/api/auth/provider/session",
        headers={"X-POMICH-Provider-Token": "wrong-provider-secret-xxxxxxxx"},
        json={"providerId": "provider-does-not-exist"},
    )
    assert denied.status_code == 401
    missing = client.post(
        "/api/auth/provider/session",
        headers={"X-POMICH-Provider-Token": "test-provider-secret-xxxxxxxx"},
        json={"providerId": "provider-does-not-exist"},
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "provider_not_found"

    from bot.order_store import update_provider_profile

    update_provider_profile(
        "provider-oleksandr",
        {"name": "Олександр", "status": "offline", "specialties": ["tow"]},
    )
    ok = client.post(
        "/api/auth/provider/session",
        headers={"X-POMICH-Provider-Token": "test-provider-secret-xxxxxxxx"},
        json={"providerId": "provider-oleksandr"},
    )
    assert ok.status_code == 200
    assert ok.json()["providerId"] == "provider-oleksandr"
    assert ok.json()["role"] == "provider"


def test_sensitive_scanner_paths_are_not_spa_fallback(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    client = TestClient(app)
    for path in ("/.env", "/.env.production", "/.git/config", "/.aws/credentials"):
        response = client.get(path)
        assert response.status_code == 404, path
