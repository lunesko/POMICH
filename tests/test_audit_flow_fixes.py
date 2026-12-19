"""Regressions for partner map-pin offers and assigned customer contact."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from bot import fastapi_app, order_store
from tests.helpers import valid_tow_order, verified_customer

app = fastapi_app.app
PROVIDER_TOKEN = "partner-secret"
PROVIDER_HEADERS = {"X-POMICH-Provider-Token": PROVIDER_TOKEN}


def _provider(provider_id: str, lat: float, lng: float, *, status: str = "online") -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    return {
        "id": provider_id,
        "name": provider_id,
        "rating": 4.8,
        "vehicle": "Service van",
        "plate": "AO 1248 CH",
        "phone": "+380000000000",
        "status": status,
        "etaMinutes": 10,
        "location": {"lat": lat, "lng": lng},
        "specialties": ["tow"],
        "serviceRadiusKm": 50,
        "verificationStatus": "verified",
        "registeredAt": now,
        "profileUpdatedAt": now,
        "lastSeenAt": now,
        "lastLocationAt": now,
        "updatedAt": now,
    }


def _provider_headers(client: TestClient, provider_id: str) -> dict:
    if order_store.get_provider_profile(provider_id) is None:
        providers = order_store.load_providers()
        providers.append(order_store.build_empty_provider_profile_shell(provider_id))
        order_store.save_providers(providers)
    response = client.post("/api/auth/provider/session", headers=PROVIDER_HEADERS, json={"providerId": provider_id})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


def _customer_headers(client: TestClient, customer_id: str) -> dict:
    from bot.api_deps import configured_customer_secret
    from bot.browser_sessions import issue_browser_login

    order_store.update_customer_profile(customer_id, {})
    verified_customer(customer_id)
    session = issue_browser_login("customer", customer_id, configured_customer_secret())
    return {"Authorization": f"Bearer {session['accessToken']}"}


def test_guest_order_resolves_telegram_chat_and_assigned_phone(monkeypatch, tmp_path) -> None:
    from tests.helpers import use_temp_store

    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", PROVIDER_TOKEN)
    client = TestClient(app)
    headers = _customer_headers(client, "guest-web-chat")
    phone = str(order_store.get_customer_profile("guest-web-chat").get("phone") or "")
    order_store.upsert_telegram_customer_profile({"id": 4242, "username": "guest_chat_user", "first_name": "Guest"})
    order_store.record_telegram_contact_phone("4242", phone)

    order_store.save_providers([_provider("p-chat", 48.6218, 22.2879)])
    created = client.post(
        "/api/orders",
        headers=headers,
        json=valid_tow_order(),
    )
    assert created.status_code == 201, created.text
    order = created.json()
    assert order["customerIdentity"]["username"] == "guest_chat_user"
    assert not order.get("customerPhone")

    offers = client.get("/api/providers/p-chat/offers", headers=_provider_headers(client, "p-chat")).json()
    assert offers, offers
    accepted = client.post(
        f"/api/providers/p-chat/offers/{offers[0]['id']}/accept",
        headers=_provider_headers(client, "p-chat"),
        json={"proposedPrice": 900},
    )
    assert accepted.status_code == 200, accepted.text

    partner_view = client.get(f"/api/orders/{order['id']}", headers=_provider_headers(client, "p-chat"))
    assert partner_view.status_code == 200, partner_view.text
    payload = partner_view.json()
    assert payload["customerIdentity"]["type"] == "telegram"
    assert payload["customerIdentity"]["username"] == "guest_chat_user"
    assert payload["customerPhone"]


def test_provider_can_request_offer_for_nearby_searching_pin(monkeypatch, tmp_path) -> None:
    from tests.helpers import use_temp_store

    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", PROVIDER_TOKEN)
    order_store.save_providers([_provider("p-map", 48.6218, 22.2879, status="offline")])
    client = TestClient(app)
    created = client.post(
        "/api/orders",
        headers=_customer_headers(client, "guest-map-pin"),
        json=valid_tow_order(),
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["id"]

    providers = order_store.load_providers()
    for provider in providers:
        if provider.get("id") == "p-map":
            provider["status"] = "online"
            now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
            provider["lastSeenAt"] = now
            provider["lastLocationAt"] = now
    order_store.save_providers(providers)

    unauthenticated = client.post(f"/api/providers/p-map/orders/{order_id}/request-offer")
    assert unauthenticated.status_code == 401

    headers = _provider_headers(client, "p-map")
    offered = client.post(f"/api/providers/p-map/orders/{order_id}/request-offer", headers=headers)
    assert offered.status_code == 200, offered.text
    body = offered.json()
    assert body["orderId"] == order_id
    assert body["providerId"] == "p-map"
    assert body["status"] == "pending"

    again = client.post(f"/api/providers/p-map/orders/{order_id}/request-offer", headers=headers)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == body["id"]

    listed = client.get("/api/providers/p-map/offers", headers=headers).json()
    assert any(item["id"] == body["id"] for item in listed)
