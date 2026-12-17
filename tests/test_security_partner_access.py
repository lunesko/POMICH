"""Partner approval gate and approximate customer location before assignment."""

from __future__ import annotations

from fastapi.testclient import TestClient

from bot.fastapi_app import app
from bot.order_store import review_provider_verification, save_order
from bot.provider_eligibility import provider_can_take_orders
from tests.helpers import eligible_provider, use_temp_store


def _client(monkeypatch, tmp_path) -> TestClient:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "test-provider-secret-xxxxxxxx")
    return TestClient(app)


def _session(client: TestClient, provider_id: str) -> dict:
    session = client.post("/api/auth/provider/session", headers={"X-POMICH-Provider-Token": "test-provider-secret-xxxxxxxx"},
                          json={"providerId": provider_id}).json()
    return {"Authorization": f"Bearer {session['accessToken']}"}


def test_partner_needs_admin_approval_when_required(monkeypatch, tmp_path) -> None:
    _client(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_REQUIRE_PARTNER_APPROVAL", "1")
    profile = eligible_provider("p-new")
    assert not provider_can_take_orders(profile)
    approved = review_provider_verification("p-new", {"status": "verified", "reviewedBy": "dispatcher"})
    assert provider_can_take_orders(approved)


def test_live_pins_show_an_area_not_the_doorstep(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    eligible_provider("p-ok")
    save_order({"id": "PM-AREA", "service": "tow", "status": "searching",
                "customerCoordinates": {"lat": 48.623456, "lng": 22.287654},
                "customerLocation": "вул. Швабська 12, кв. 4, Ужгород",
                "customerComment": "Біля під'їзду 3"})
    pins = client.get("/api/map/orders/nearby", headers=_session(client, "p-ok"),
                      params={"lat": 48.62, "lng": 22.29, "radius_km": 10}).json()
    pin = next(item for item in pins if item["id"] == "PM-AREA")
    assert pin["customerCoordinates"] == {"lat": 48.62, "lng": 22.29}
    assert pin["customerLocation"] == "Ужгород"
    assert "customerComment" not in pin


def test_idle_guests_are_purged_but_guests_with_orders_stay(monkeypatch, tmp_path) -> None:
    from datetime import datetime, timedelta, timezone

    from bot import order_store
    from bot.data_lifecycle import purge_idle_guests

    use_temp_store(monkeypatch, tmp_path)
    old = (datetime.now(timezone.utc) - timedelta(days=30)).replace(tzinfo=None).isoformat() + "Z"
    order_store.save_customer_profiles([
        {"id": "guest-idle", "createdAt": old, "updatedAt": old},
        {"id": "guest-buyer", "createdAt": old, "updatedAt": old},
    ])
    save_order({"service": "tow", "status": "completed", "customerId": "guest-buyer",
                "customerCoordinates": {"lat": 48.62, "lng": 22.28}})
    result = purge_idle_guests()
    remaining = {profile["id"] for profile in order_store.load_customer_profiles()}
    assert "guest-idle" in result["customerIds"]
    assert remaining == {"guest-buyer"}


def test_unstructured_pickup_address_is_not_used_as_public_area():
    from bot.order_store import approximate_area_label
    assert approximate_area_label("Private street 12 apartment 4") != "Private street 12 apartment 4"
