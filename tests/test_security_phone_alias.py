"""Phone-linked aliases must not grant access to another person's orders.

Order history, order reads and cancellation accept "alias" customer ids that share
the caller's profile phone. A phone typed into a profile is not proof of ownership,
so only a verified phone may link two customer identities.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from bot.fastapi_app import app
from bot.order_store import get_customer_profile, save_order
from tests.helpers import use_temp_store, verified_customer


def _client(monkeypatch, tmp_path) -> TestClient:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "test-customer-secret-xxxxxxxx")
    monkeypatch.setenv("POMICH_PROVIDER_TOKEN", "test-provider-secret-xxxxxxxx")
    return TestClient(app)


def _guest(client: TestClient) -> dict:
    return client.post("/api/auth/customer/guest/session", json={}).json()


def _auth(session: dict) -> dict:
    return {"Authorization": f"Bearer {session['accessToken']}"}


def _owner_with_order(client: TestClient) -> tuple[dict, dict, str]:
    owner = _guest(client)
    verified_customer(owner["customerId"])
    phone = get_customer_profile(owner["customerId"])["phone"]
    order = save_order({
        "service": "tow",
        "status": "searching",
        "customerId": owner["customerId"],
        "customerCoordinates": {"lat": 48.62, "lng": 22.28},
    })
    return owner, order, phone


def test_unverified_partner_profile_cannot_claim_a_customers_phone(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _owner, _order, phone = _owner_with_order(client)
    other = _guest(client)

    # A partner profile linked to another account must not hold a phone that a
    # registered customer already owns.
    partner = client.post("/api/auth/provider/self/session", headers=_auth(other),
                          json={"customerId": other["customerId"]}).json()
    provider_resp = client.patch(f"/api/providers/{partner['providerId']}/profile", headers=_auth(partner), json={
        "name": "Other", "phone": phone, "vehicle": "Van", "plate": "AA1234BB",
        "specialties": ["tow"], "city": "Ужгород",
    })
    provider_claimed_phone = provider_resp.status_code == 200

    client.patch(f"/api/customers/{other['customerId']}/profile", headers=_auth(other),
                 json={"name": "Other", "phone": phone})
    customer_claimed_phone = (get_customer_profile(other["customerId"]) or {}).get("phone") == phone

    assert not (provider_claimed_phone and customer_claimed_phone), \
        "another account stored a registered customer's phone without verifying it"
    other_profile = get_customer_profile(other["customerId"]) or {}
    assert other_profile.get("verificationStatus") != "verified", \
        "another account inherited the owner's phone verification"


def test_unverified_matching_phone_does_not_unlock_foreign_orders(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    owner, order, phone = _owner_with_order(client)
    other = _guest(client)

    # Simulate any path that leaves the same, unverified phone on another profile.
    from bot import order_store
    profiles = order_store.load_customer_profiles()
    for profile in profiles:
        if profile.get("id") == other["customerId"]:
            profile["phone"] = phone
            profile["verificationStatus"] = "unverified"
    order_store.save_customer_profiles(profiles)

    history = client.get(f"/api/customers/{owner['customerId']}/orders", headers=_auth(other))
    read = client.get(f"/api/orders/{order['id']}", headers=_auth(other))

    assert history.status_code == 403, history.text
    assert read.status_code == 403, read.text


def test_typed_partner_phone_does_not_hand_over_the_partner_account(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    from bot.order_store import update_provider_profile

    from bot.order_store import verify_provider_phone_otp
    update_provider_profile("provider-owner", {
        "name": "Owner Partner", "phone": "+380671112233", "vehicle": "Van", "plate": "AA1234BB",
        "specialties": ["tow"], "city": "Ужгород", "serviceRadiusKm": 15,
    })
    verify_provider_phone_otp("provider-owner")
    other = _guest(client)
    client.patch(f"/api/customers/{other['customerId']}/profile", headers=_auth(other),
                 json={"name": "Other", "phone": "+380671112233"})
    session = client.post("/api/auth/provider/self/session", headers=_auth(other),
                          json={"customerId": other["customerId"]})
    assert not (session.status_code == 200 and session.json().get("providerId") == "provider-owner"), \
        "typing a partner's phone handed over that partner's account"


def test_unregistered_partner_cannot_scrape_live_customer_locations(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    owner, order, _phone = _owner_with_order(client)  # searching order in Uzhhorod
    stranger = _guest(client)
    partner = client.post("/api/auth/provider/self/session", headers=_auth(stranger),
                          json={"customerId": stranger["customerId"]})
    assert partner.status_code == 200  # any guest gets a partner session today
    # Kyiv, ~600 km away, with a country-wide radius.
    pins = client.get("/api/map/orders/nearby", headers=_auth(partner.json()),
                      params={"lat": 50.45, "lng": 30.52, "radius_km": 5000})
    leaked = pins.status_code == 200 and any(item.get("id") == order["id"] for item in pins.json())
    assert not leaked, "an unregistered partner session read live customer coordinates country-wide"
