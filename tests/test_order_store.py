from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from bot.dispatch_config import DISPATCH_WAVE1_SIZE, DISPATCH_WAVE2_SIZE, DISPATCH_WAVE_WAIT_SECONDS
from bot.order_store import (
    DispatchConflict,
    InvalidStatusTransition,
    MAX_PROVIDER_OFFERS,
    ACCEPTED_IDLE_TIMEOUT_SECONDS,
    OFFER_TIMEOUT_SECONDS,
    accept_offer,
    apply_provider_presence_ttl,
    confirm_order_price,
    decline_offer,
    dispatch_order,
    enrich_order_for_client,
    expire_stale_dispatch,
    get_order,
    get_provider_offers,
    get_provider_profile,
    get_provider_public_card,
    get_telegram_session,
    list_provider_public_reviews,
    load_offers,
    load_orders,
    load_providers,
    merge_directory_providers,
    nearby_searching_orders,
    partner_telegram_user_ids_for_order,
    redispatch_searching_orders_for_provider,
    resolve_provider_telegram_user_id,
    review_provider_verification,
    save_order,
    save_offers,
    save_providers,
    save_telegram_session,
    submit_provider_verification,
    update_order_status,
    update_provider_order_status,
    update_provider_presence,
    update_provider_profile,
    update_customer_profile,
)


def test_nearby_searching_orders_excludes_completed_and_cancelled(tmp_path):
    store_path = tmp_path / "orders.json"
    coords = {"lat": 48.62, "lng": 22.28}
    save_order(
        {"id": "PM-OPEN", "service": "tow", "status": "searching", "customerCoordinates": coords},
        store_path=store_path,
    )
    save_order(
        {"id": "PM-DONE", "service": "tow", "status": "completed", "customerCoordinates": coords},
        store_path=store_path,
    )
    save_order(
        {"id": "PM-CANCEL", "service": "tow", "status": "cancelled", "customerCoordinates": coords},
        store_path=store_path,
    )
    save_order(
        {
            "id": "PM-TAKEN",
            "service": "tow",
            "status": "searching",
            "assignedProviderId": "p1",
            "customerCoordinates": coords,
        },
        store_path=store_path,
    )

    nearby = nearby_searching_orders(48.62, 22.28, radius_km=20, order_store_path=store_path)
    assert {item["id"] for item in nearby} == {"PM-OPEN"}


def test_save_order_persists_to_json(tmp_path):
    store_path = tmp_path / "orders.json"

    order = save_order({
        "service": "tow",
        "customerLocation": "вул. Собранецька",
        "destination": "СТО",
        "distanceKm": 3.2,
    }, store_path=store_path)

    assert order["id"].startswith("PM-")
    assert len(load_orders(store_path)) == 1
    assert load_orders(store_path)[0]["service"] == "tow"


def test_update_order_status_adds_history(tmp_path):
    store_path = tmp_path / "orders.json"
    order = save_order({"service": "tow"}, store_path=store_path)

    updated = update_order_status(order["id"], "accepted", store_path=store_path)

    assert updated is not None
    assert updated["status"] == "accepted"
    assert updated["statusHistory"][-1]["status"] == "accepted"


def test_update_order_status_rejects_invalid_transition(tmp_path):
    store_path = tmp_path / "orders.json"
    order = save_order({"service": "tow"}, store_path=store_path)

    with pytest.raises(InvalidStatusTransition):
        update_order_status(order["id"], "completed", store_path=store_path)


def test_telegram_session_persists_location(tmp_path):
    store_path = tmp_path / "telegram_sessions.json"

    save_telegram_session("42", {"location": {"latitude": 48.62, "longitude": 22.28}}, store_path=store_path)

    session = get_telegram_session("42", store_path=store_path)
    assert session is not None
    assert session["location"]["latitude"] == 48.62


def test_provider_presence_updates_and_persists(tmp_path):
    store_path = tmp_path / "providers.json"

    updated = update_provider_presence(
        "provider-oleksandr",
        {"status": "offline", "location": {"lat": 48.63, "lng": 22.27}},
        store_path=store_path,
    )

    providers = load_providers(store_path)
    assert updated["status"] == "offline"
    assert providers[0]["id"] == "provider-oleksandr"
    assert providers[0]["status"] == "offline"


def test_provider_profile_registration_updates_capabilities(tmp_path):
    store_path = tmp_path / "providers.json"

    updated = update_provider_profile(
        "provider-oleksandr",
        {
            "name": "Олександр",
            "phone": "+380671112233",
            "vehicle": "Volkswagen Transporter",
            "plate": "AO 1248 CH",
            "specialties": ["tow", "fuel", "fuel", "unknown"],
            "serviceRadiusKm": 12,
        },
        store_path=store_path,
    )

    assert updated["registeredAt"]
    assert updated["specialties"] == ["tow", "fuel"]
    assert updated["serviceRadiusKm"] == 12


def test_new_provider_requires_otp_before_online(tmp_path):
    store_path = tmp_path / "providers.json"

    created = update_provider_profile(
        "provider-new",
        {
            "name": "Новий партнер",
            "phone": "+380501112233",
            "vehicle": "Iveco Daily",
            "plate": "AA 1122 BB",
            "specialties": ["tow"],
            "serviceRadiusKm": 12,
        },
        store_path=store_path,
    )

    assert created["verificationStatus"] == "unverified"

    with pytest.raises(ValueError, match="provider verification"):
        update_provider_presence(
            "provider-new",
            {"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
            store_path=store_path,
        )

    from bot.order_store import verify_provider_phone_otp

    verified = verify_provider_phone_otp("provider-new", store_path=store_path)
    online = update_provider_presence(
        "provider-new",
        {"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
        store_path=store_path,
    )

    assert verified["verificationStatus"] == "verified"
    assert verified["verification"]["phone"] is True
    assert online["status"] == "online"


def test_unregistered_provider_cannot_go_online(tmp_path):
    store_path = tmp_path / "providers.json"

    with pytest.raises(ValueError):
        update_provider_presence(
            "provider-new",
            {"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
            store_path=store_path,
        )


def test_presence_promotes_linked_verified_customer_shell(tmp_path, monkeypatch):
    from bot.order_store import (
        get_provider_profile,
        load_customer_profiles,
        save_customer_profiles,
        update_provider_presence,
    )

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    provider_path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr("bot.order_store._default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)
    monkeypatch.setenv("POMICH_STORAGE_BACKEND", "json")

    update_customer_profile(
        "tg-55",
        {
            "name": "Партнер",
            "phone": "+380509998877",
            "city": "Ужгород",
            "preferredRole": "provider",
            "linkedProviderId": "provider-tg-55",
            "rolesRegistered": ["customer", "provider"],
        },
        store_path=customer_path,
    )
    profiles = load_customer_profiles(customer_path)
    for profile in profiles:
        if str(profile.get("id")) == "tg-55":
            profile["verificationStatus"] = "verified"
            profile["verification"] = {"phone": True}
    save_customer_profiles(profiles, customer_path)

    with pytest.raises(ValueError, match="complete"):
        update_provider_presence(
            "provider-tg-55",
            {"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
            store_path=provider_path,
        )

    from bot.order_store import update_provider_profile

    update_provider_profile(
        "provider-tg-55",
        {
            "name": "Партнер",
            "phone": "+380509998877",
            "vehicle": "Автодопомога",
            "plate": "AO 5555 CH",
            "specialties": ["tow"],
            "serviceRadiusKm": 15,
        },
        store_path=provider_path,
    )

    online = update_provider_presence(
        "provider-tg-55",
        {"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
        store_path=provider_path,
    )
    assert online["status"] == "online"
    assert online.get("registeredAt")
    loaded = get_provider_profile("provider-tg-55", provider_path)
    assert loaded is not None
    assert loaded["status"] == "online"
    assert loaded.get("plate") == "AO 5555 CH"


def test_provider_presence_ttl_expires_online_provider():
    stale_provider = {
        "id": "provider-stale",
        "status": "online",
        "lastSeenAt": (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=90)).isoformat(timespec="seconds"),
    }

    providers = apply_provider_presence_ttl([stale_provider])

    assert providers[0]["status"] == "offline"
    assert providers[0]["stale"] is True


def _provider(provider_id, lat, lng, specialties=None, status="online", radius=50, assigned_order_id=None, last_seen_at=None):
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    payload = {
        "id": provider_id,
        "name": provider_id,
        "rating": 4.8,
        "vehicle": "Service van",
        "plate": "AO 1248 CH",
        "phone": "+380000000000",
        "telegram": "pomich_help_bot",
        "status": status,
        "etaMinutes": 10,
        "location": {"lat": lat, "lng": lng},
        "specialties": specialties or ["tow"],
        "serviceRadiusKm": radius,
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
        "lastSeenAt": last_seen_at or now,
        "lastLocationAt": last_seen_at or now,
        "updatedAt": last_seen_at or now,
    }
    if assigned_order_id:
        payload["assignedOrderId"] = assigned_order_id
    return payload


def test_dispatch_wave1_sends_three_nearest_eligible_offers(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    pickup = {"lat": 48.6208, "lng": 22.2879}
    stale_time = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=120)).isoformat(timespec="seconds")

    save_providers(
        [
            _provider("p1", 48.6218, 22.2879),
            _provider("p2", 48.6228, 22.2879),
            _provider("p3", 48.6238, 22.2879),
            _provider("p4", 48.6248, 22.2879),
            _provider("p5", 48.6258, 22.2879),
            _provider("p6", 48.6268, 22.2879),
            _provider("wrong-service", 48.621, 22.2879, specialties=["fuel"]),
            _provider("offline", 48.621, 22.2879, status="offline"),
            _provider("busy", 48.621, 22.2879, assigned_order_id="PM-BUSY"),
            _provider("stale", 48.621, 22.2879, last_seen_at=stale_time),
        ],
        provider_path,
    )
    order = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)

    dispatched = dispatch_order(order["id"], order_path, provider_path, offer_path)
    offers = load_offers(offer_path)

    assert dispatched is not None
    assert dispatched["dispatchState"] == "OFFERS_SENT"
    assert dispatched["dispatchInfo"]["offersSent"] == DISPATCH_WAVE1_SIZE
    assert dispatched["dispatchInfo"]["wave"] == 1
    assert dispatched["dispatchInfo"]["serviceInitialRadiusKm"] == 30  # tow
    assert [offer["providerId"] for offer in offers] == ["p1", "p2", "p3"]
    assert all(offer["status"] == "pending" for offer in offers)


def test_dispatch_wave2_adds_next_providers_after_wait(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    pickup = {"lat": 48.6208, "lng": 22.2879}

    save_providers(
        [
            _provider("p1", 48.6218, 22.2879, specialties=["wheel"]),
            _provider("p2", 48.6228, 22.2879, specialties=["wheel"]),
            _provider("p3", 48.6238, 22.2879, specialties=["wheel"]),
            _provider("p4", 48.6248, 22.2879, specialties=["wheel"]),
            _provider("p5", 48.6258, 22.2879, specialties=["wheel"]),
            _provider("p6", 48.6268, 22.2879, specialties=["wheel"]),
            _provider("p7", 48.6278, 22.2879, specialties=["wheel"]),
            _provider("p8", 48.6288, 22.2879, specialties=["wheel"]),
        ],
        provider_path,
    )
    order = save_order({"service": "wheel", "customerCoordinates": pickup}, store_path=order_path)
    first = dispatch_order(order["id"], order_path, provider_path, offer_path)
    assert first["dispatchInfo"]["offersSent"] == DISPATCH_WAVE1_SIZE
    assert first["dispatchInfo"]["wave"] == 1
    assert first["dispatchInfo"]["serviceInitialRadiusKm"] == 10
    assert first["dispatchInfo"]["nextWaveAt"]

    # Force wave due immediately.
    orders = load_orders(order_path)
    target = next(item for item in orders if item["id"] == order["id"])
    past = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)).isoformat(timespec="seconds") + "Z"
    target["dispatchInfo"]["nextWaveAt"] = past
    from bot.order_store import _write_json_atomic

    _write_json_atomic(order_path, orders)

    expire_stale_dispatch(order_path, offer_path, provider_path)
    offers = load_offers(offer_path)
    second = get_order(order["id"], order_path)

    assert second["dispatchInfo"]["wave"] == 2
    assert second["dispatchInfo"]["offersSent"] == DISPATCH_WAVE1_SIZE + DISPATCH_WAVE2_SIZE
    assert len(offers) == DISPATCH_WAVE1_SIZE + DISPATCH_WAVE2_SIZE
    assert {offer["providerId"] for offer in offers} == {"p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8"}


def test_provider_offer_payload_has_only_approximate_coordinates(tmp_path, monkeypatch):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)
    pickup = {"lat": 48.6208, "lng": 22.2879}

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order(
        {
            "service": "tow",
            "customerCoordinates": pickup,
            "customerLocation": "вул. Швабська, Ужгород",
            "vehicleState": "Не заводиться",
        },
        store_path=order_path,
    )
    dispatch_order(order["id"], order_path, provider_path, offer_path)

    offers = get_provider_offers("p1", order_path, offer_path)

    assert len(offers) == 1
    # Privacy: before assignment the partner sees an area, not the exact point or address.
    assert offers[0]["customerCoordinates"] == {"lat": 48.62, "lng": 22.29}
    assert offers[0]["customerCoordinates"] != pickup
    assert offers[0]["approximateLocation"] == "Ужгород"
    assert offers[0]["locationPrecision"] == "approximate"
    assert offers[0]["vehicleState"] == "Не заводиться"
    assert offers[0]["distanceKm"] >= 0
    assert offers[0]["distanceKm"] * 2 == int(offers[0]["distanceKm"] * 2)
    assert offers[0]["etaMinutes"] >= 2


def test_dispatch_reports_no_providers_when_none_are_eligible(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("tow-only", 48.621, 22.2879, specialties=["tow"])], provider_path)
    order = save_order({"service": "fuel", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)

    dispatched = dispatch_order(order["id"], order_path, provider_path, offer_path)

    assert dispatched is not None
    assert dispatched["dispatchState"] == "NO_PROVIDERS_AVAILABLE"
    assert dispatched["dispatchInfo"]["offersSent"] == 0
    assert load_offers(offer_path) == []


def test_dispatch_skips_unverified_provider(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    unverified = _provider("pending-provider", 48.621, 22.2879)
    unverified["verificationStatus"] = "pending"

    save_providers([unverified], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)

    dispatched = dispatch_order(order["id"], order_path, provider_path, offer_path)

    assert dispatched is not None
    assert dispatched["dispatchState"] == "NO_PROVIDERS_AVAILABLE"
    assert dispatched["dispatchInfo"]["eligibleProviders"] == 0


def test_dispatch_reoffers_provider_after_offer_expires(tmp_path, monkeypatch):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    pickup = {"lat": 48.6208, "lng": 22.2879}

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offers = load_offers(offer_path)
    assert len(offers) == 1
    offers[0]["status"] = "expired"
    save_offers(offers, offer_path)

    redispatched = dispatch_order(order["id"], order_path, provider_path, offer_path)
    active_offers = [offer for offer in load_offers(offer_path) if offer.get("status") == "pending"]

    assert redispatched is not None
    assert redispatched["dispatchState"] == "OFFERS_SENT"
    assert len(active_offers) == 1
    assert active_offers[0]["providerId"] == "p1"


def test_dispatch_keeps_offers_sent_when_pending_already_exist(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    pickup = {"lat": 48.6208, "lng": 22.2879}

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)
    first = dispatch_order(order["id"], order_path, provider_path, offer_path)
    assert first is not None
    assert first["dispatchState"] == "OFFERS_SENT"
    pending_before = [offer for offer in load_offers(offer_path) if offer.get("status") == "pending"]
    assert len(pending_before) == 1

    # Block new candidates (same provider already offered as pending) — must not flip to NO_PROVIDERS.
    again = dispatch_order(order["id"], order_path, provider_path, offer_path)
    assert again is not None
    assert again["dispatchState"] == "OFFERS_SENT"
    pending_after = [offer for offer in load_offers(offer_path) if offer.get("status") == "pending"]
    assert len(pending_after) == 1


def test_expire_stale_auto_retries_exhausted_searching_offers(tmp_path, monkeypatch):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    monkeypatch.setenv("POMICH_ORDER_STORE_PATH", str(order_path))
    monkeypatch.setenv("POMICH_PROVIDER_STORE_PATH", str(provider_path))
    monkeypatch.setenv("POMICH_OFFER_STORE_PATH", str(offer_path))
    pickup = {"lat": 48.6208, "lng": 22.2879}

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offers = load_offers(offer_path)
    assert len(offers) == 1
    offers[0]["expiresAt"] = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=5)).isoformat(timespec="seconds") + "Z"
    save_offers(offers, offer_path)

    expire_stale_dispatch(order_path, offer_path, provider_path)
    pending = [offer for offer in load_offers(offer_path) if offer.get("status") == "pending"]
    refreshed = get_order(order["id"], order_path, provider_path)

    assert refreshed is not None
    assert refreshed["status"] == "searching"
    assert int((refreshed.get("dispatchInfo") or {}).get("autoRetryCount") or 0) >= 1
    assert len(pending) == 1


def test_incomplete_provider_cannot_go_online_without_plate(tmp_path):
    store_path = tmp_path / "providers.json"
    from bot.order_store import is_provider_profile_complete, update_provider_profile, verify_provider_phone_otp

    created = update_provider_profile(
        "provider-no-plate",
        {
            "name": "Без номера",
            "phone": "+380501112244",
            "vehicle": "Iveco Daily",
            "plate": "",
            "specialties": ["tow"],
            "serviceRadiusKm": 12,
        },
        store_path=store_path,
    )
    # Force empty plate after registration (normalize may leave blank)
    providers = load_providers(store_path)
    for provider in providers:
        if provider.get("id") == "provider-no-plate":
            provider["plate"] = ""
    save_providers(providers, store_path)
    verify_provider_phone_otp("provider-no-plate", store_path=store_path)
    assert is_provider_profile_complete(get_provider_profile("provider-no-plate", store_path)) is False

    with pytest.raises(ValueError, match="complete"):
        update_provider_presence(
            "provider-no-plate",
            {"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
            store_path=store_path,
        )
    assert created["registeredAt"]


def test_redispatch_offers_searching_orders_when_provider_goes_online(tmp_path, monkeypatch):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"
    monkeypatch.setenv("POMICH_ORDER_STORE_PATH", str(order_path))
    monkeypatch.setenv("POMICH_PROVIDER_STORE_PATH", str(provider_path))
    monkeypatch.setenv("POMICH_OFFER_STORE_PATH", str(offer_path))
    pickup = {"lat": 48.6208, "lng": 22.2879}

    save_providers([_provider("p1", 48.6218, 22.2879, status="offline")], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)
    initial = dispatch_order(order["id"], order_path, provider_path, offer_path)

    assert initial is not None
    assert initial["dispatchState"] == "NO_PROVIDERS_AVAILABLE"
    assert load_offers(offer_path) == []

    update_provider_presence(
        "p1",
        {"status": "online", "location": {"lat": 48.6218, "lng": 22.2879}},
        store_path=provider_path,
    )

    offers = load_offers(offer_path)
    assert len(offers) == 1
    assert offers[0]["providerId"] == "p1"
    assert offers[0]["orderId"] == order["id"]


def test_accept_offer_requires_proposed_price(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]

    with pytest.raises(DispatchConflict) as exc_info:
        accept_offer(offer["id"], "p1", order_path, provider_path, offer_path)
    assert exc_info.value.code == "PRICE_REQUIRED"


def test_customer_can_confirm_partner_price(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]
    accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=980, price_note="Подача включена")

    confirmed = confirm_order_price(order["id"], order_path, offer_path)

    assert confirmed["status"] == "price_confirmed"
    assert confirmed["partnerProposedPrice"] == 980
    assert confirmed["priceConfirmedAt"]


def test_accept_offer_exposes_partner_price_and_identity_for_customer(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    partner = _provider("p1", 48.6218, 22.2879)
    partner["name"] = "Віталій"
    save_providers([partner], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]

    accepted = accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=1500)
    polled = get_order(order["id"], order_path, provider_path)

    assert accepted["order"]["status"] == "accepted"
    assert accepted["order"]["partnerProposedPrice"] == 1500
    assert accepted["order"]["assignedProvider"]["name"] == "Віталій"
    assert polled is not None
    assert polled["status"] == "accepted"
    assert polled["partnerProposedPrice"] == 1500
    assert polled["providerName"] == "Віталій"
    assert polled["assignedProvider"]["name"] == "Віталій"


def test_offer_timeout_default_allows_partner_to_enter_price():
    assert OFFER_TIMEOUT_SECONDS >= 60


def test_accepted_idle_timeout_defaults_to_fifteen_minutes():
    assert ACCEPTED_IDLE_TIMEOUT_SECONDS == 900


def test_idle_accepted_order_is_cancelled_after_timeout(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]
    accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=1200)

    orders = load_orders(order_path)
    stale_at = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=ACCEPTED_IDLE_TIMEOUT_SECONDS + 5)).isoformat(timespec="seconds") + "Z"
    orders[0]["acceptedAt"] = stale_at
    orders[0]["updatedAt"] = stale_at
    from bot.order_store import _write_json_atomic

    _write_json_atomic(order_path, orders)

    cancelled = expire_stale_dispatch(order_path, offer_path, provider_path)
    persisted = get_order(order["id"], order_path, provider_path)
    provider = next(item for item in load_providers(provider_path) if item["id"] == "p1")

    assert len(cancelled) == 1
    assert cancelled[0]["id"] == order["id"]
    assert persisted["status"] == "cancelled"
    assert persisted["cancelReason"] == "accepted_idle_timeout"
    assert any(event.get("type") == "ORDER_ACCEPTED_TIMEOUT" for event in persisted.get("dispatchEvents") or [])
    assert provider["status"] == "online"
    assert not provider.get("assignedOrderId")


def test_recent_accepted_order_is_not_cancelled_by_idle_timeout(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]
    accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=1200)

    cancelled = expire_stale_dispatch(order_path, offer_path, provider_path)
    persisted = get_order(order["id"], order_path, provider_path)

    assert cancelled == []
    assert persisted["status"] == "accepted"
    assert persisted["acceptedIdleTimeoutSeconds"] == ACCEPTED_IDLE_TIMEOUT_SECONDS
    assert persisted.get("acceptedIdleExpiresAt")


def test_confirm_price_rejected_after_accepted_idle_timeout(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]
    accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=1200)

    orders = load_orders(order_path)
    stale_at = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=ACCEPTED_IDLE_TIMEOUT_SECONDS + 5)).isoformat(timespec="seconds") + "Z"
    orders[0]["acceptedAt"] = stale_at
    from bot.order_store import _write_json_atomic

    _write_json_atomic(order_path, orders)

    with pytest.raises(DispatchConflict) as exc_info:
        confirm_order_price(order["id"], order_path, offer_path)
    assert exc_info.value.code == "ORDER_ACCEPTED_TIMEOUT"
    assert get_order(order["id"], order_path, provider_path)["status"] == "cancelled"


def test_provider_can_decline_offer_and_cannot_accept_it_later(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]

    declined = decline_offer(offer["id"], "p1", order_path, offer_path)

    assert declined["status"] == "declined"
    assert get_provider_offers("p1", order_path, offer_path) == []
    with pytest.raises(DispatchConflict) as exc_info:
        accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=1200)
    assert exc_info.value.code == "OFFER_DECLINED"

    # Presence heartbeat / redispatch must not recreate the same offer for this partner.
    redispatched = dispatch_order(order["id"], order_path, provider_path, offer_path)
    assert redispatched is not None
    assert get_provider_offers("p1", order_path, offer_path) == []
    assert all(
        not (item.get("providerId") == "p1" and item.get("status") == "pending")
        for item in load_offers(offer_path)
    )


def test_expired_offer_disappears_from_provider_queue(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offers = load_offers(offer_path)
    offers[0]["expiresAt"] = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)).isoformat(timespec="seconds")
    save_offers(offers, offer_path)

    assert get_provider_offers("p1", order_path, offer_path) == []
    assert load_offers(offer_path)[0]["status"] == "expired"


def test_first_provider_acceptance_wins_and_loser_gets_conflict(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers(
        [
            _provider("p1", 48.6218, 22.2879),
            _provider("p2", 48.6228, 22.2879),
        ],
        provider_path,
    )
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    pending_offers = load_offers(offer_path)

    def try_accept(offer):
        try:
            result = accept_offer(offer["id"], offer["providerId"], order_path, provider_path, offer_path, proposed_price=1200)
            return ("accepted", result["provider"]["id"])
        except DispatchConflict as exc:
            return ("conflict", exc.code)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(try_accept, pending_offers))

    result_counts = Counter(result[0] for result in results)
    persisted_offers = load_offers(offer_path)
    persisted_order = load_orders(order_path)[0]
    providers = {provider["id"]: provider for provider in load_providers(provider_path)}
    accepted_provider_id = next(value for status, value in results if status == "accepted")

    assert result_counts == {"accepted": 1, "conflict": 1}
    assert ("conflict", "ORDER_ALREADY_ACCEPTED") in results
    assert Counter(offer["status"] for offer in persisted_offers) == {"accepted": 1, "lost": 1}
    assert persisted_order["status"] == "accepted"
    assert persisted_order["partnerProposedPrice"] == 1200
    assert persisted_order["assignedProviderId"] == accepted_provider_id
    assert providers[accepted_provider_id]["status"] == "busy"
    assert providers[accepted_provider_id]["assignedOrderId"] == persisted_order["id"]


def test_assigned_provider_drives_order_lifecycle_and_returns_online(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]
    accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=1500)
    confirm_order_price(order["id"], order_path, offer_path)

    assert update_provider_order_status("p1", order["id"], "en_route", order_path, provider_path, offer_path)["status"] == "en_route"
    assert update_provider_order_status("p1", order["id"], "arrived", order_path, provider_path, offer_path)["status"] == "arrived"
    assert update_provider_order_status("p1", order["id"], "in_progress", order_path, provider_path, offer_path)["status"] == "in_progress"
    assert update_provider_order_status("p1", order["id"], "completed", order_path, provider_path, offer_path)["status"] == "completed"

    provider = load_providers(provider_path)[0]
    assert provider["status"] == "online"
    assert "assignedOrderId" not in provider


def test_completed_order_does_not_reappear_in_provider_offers(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    offer_path = tmp_path / "offers.json"

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({"service": "tow", "customerCoordinates": {"lat": 48.6208, "lng": 22.2879}}, store_path=order_path)
    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offer = load_offers(offer_path)[0]
    accept_offer(offer["id"], "p1", order_path, provider_path, offer_path, proposed_price=1200)
    confirm_order_price(order["id"], order_path, offer_path)

    update_provider_order_status("p1", order["id"], "en_route", order_path, provider_path, offer_path)
    update_provider_order_status("p1", order["id"], "arrived", order_path, provider_path, offer_path)
    update_provider_order_status("p1", order["id"], "in_progress", order_path, provider_path, offer_path)
    update_provider_order_status("p1", order["id"], "completed", order_path, provider_path, offer_path)

    assert get_provider_offers("p1", order_path, offer_path) == []
    redispatch_searching_orders_for_provider("p1", order_path, provider_path, offer_path)
    assert get_provider_offers("p1", order_path, offer_path) == []
    assert all(item.get("status") != "pending" for item in load_offers(offer_path) if item.get("orderId") == order["id"])


def test_nearby_searching_orders_exclude_terminal_and_assigned(tmp_path):
    import json

    order_path = tmp_path / "orders.json"
    pickup = {"lat": 48.6208, "lng": 22.2879}
    live = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)
    cancelled = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)
    update_order_status(cancelled["id"], "cancelled", store_path=order_path)
    accepted = save_order({"service": "tow", "customerCoordinates": pickup}, store_path=order_path)
    update_order_status(accepted["id"], "accepted", store_path=order_path)

    orders = load_orders(order_path)
    orders.extend(
        [
            {
                "id": "PM-DONE",
                "status": "completed",
                "service": "tow",
                "customerCoordinates": pickup,
            },
            {
                "id": "PM-EMPTY",
                "service": "tow",
                "customerCoordinates": pickup,
            },
            {
                "id": "PM-ASSIGNED",
                "status": "searching",
                "service": "tow",
                "assignedProviderId": "p1",
                "customerCoordinates": pickup,
            },
        ]
    )
    order_path.write_text(json.dumps(orders), encoding="utf-8")

    pins = nearby_searching_orders(48.6208, 22.2879, radius_km=20, order_store_path=order_path)
    ids = {item["id"] for item in pins}
    assert ids == {live["id"]}
    assert all(item["status"] == "searching" for item in pins)


def test_phone_login_finds_guest_partner_via_provider_phone(tmp_path):
    """After partner registration, phone login must resolve guest-{id} via provider-{id}."""
    from bot.order_store import (
        find_registered_customer_by_phone,
        resolve_customer_id_for_provider,
        update_provider_profile,
    )

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"

    update_customer_profile(
        "guest-vitaliy",
        {"name": "Віталій", "phone": "", "preferredRole": "provider"},
        store_path=customer_path,
    )
    update_provider_profile(
        "provider-guest-vitaliy",
        {
            "name": "Віталій",
            "phone": "+380661007434",
            "city": "Ужгород",
            "vehicle": "Volkswagen Crafter",
            "plate": "BX5874HX",
            "specialties": ["tow"],
            "serviceRadiusKm": 15,
        },
        store_path=provider_path,
    )

    # Provider save syncs customer on the default customer store; mirror that link here.
    update_customer_profile(
        "guest-vitaliy",
        {
            "name": "Віталій",
            "phone": "+380661007434",
            "linkedProviderId": "provider-guest-vitaliy",
            "preferredRole": "provider",
        },
        store_path=customer_path,
    )

    assert resolve_customer_id_for_provider("provider-guest-vitaliy", customer_path) == "guest-vitaliy"

    found = find_registered_customer_by_phone("+380661007434", store_path=customer_path)
    assert found is not None
    assert found["id"] == "guest-vitaliy"
    assert found.get("linkedProviderId") == "provider-guest-vitaliy"


def test_customer_profile_does_not_auto_verify_on_save(tmp_path):
    store_path = tmp_path / "customers.json"
    created = update_customer_profile(
        "customer-vitaliy",
        {"name": "Виталий", "phone": "+380661007434"},
        store_path=store_path,
    )

    assert created["verificationStatus"] == "unverified"
    assert created["verification"]["phone"] is False


def test_duplicate_phone_registration_rejected(tmp_path):
    store_path = tmp_path / "customers.json"
    update_customer_profile(
        "tg-829741830",
        {"name": "Vitaliy", "phone": "+380661007434", "city": "Ужгород"},
        store_path=store_path,
    )

    with pytest.raises(ValueError, match="phone_already_registered"):
        update_customer_profile(
            "guest-browser-1",
            {"name": "Інший", "phone": "+380661007434", "city": "Київ"},
            store_path=store_path,
        )


def test_update_own_phone_unchanged_succeeds_with_legacy_guest_duplicate(tmp_path):
    from bot.order_store import load_customer_profiles, save_customer_profiles

    store_path = tmp_path / "customers.json"
    update_customer_profile(
        "tg-829741830",
        {"name": "PowerGear", "phone": "+380635236801", "city": "Ужгород"},
        store_path=store_path,
    )
    profiles = load_customer_profiles(store_path)
    profiles.append(
        {
            "id": "guest-old",
            "name": "PowerGear",
            "phone": "+380635236801",
            "city": "Ужгород",
            "verificationStatus": "verified",
        }
    )
    save_customer_profiles(profiles, store_path)

    updated = update_customer_profile(
        "tg-829741830",
        {
            "name": "PowerGear",
            "phone": "+380635236801",
            "city": "Ужгород",
            "email": "power@example.com",
        },
        store_path=store_path,
    )

    assert updated["phone"] == "+380635236801"
    assert updated["email"] == "power@example.com"


def test_update_own_phone_allowed_when_on_linked_provider_with_tg_duplicate(tmp_path, monkeypatch):
    from bot.order_store import update_provider_profile

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)

    update_customer_profile(
        "tg-829741830",
        {"name": "PowerGear", "phone": "+380635236801", "city": "Ужгород"},
        store_path=customer_path,
    )
    update_customer_profile(
        "guest-browser",
        {"name": "PowerGear", "city": "Ужгород"},
        store_path=customer_path,
    )
    update_provider_profile(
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
        store_path=provider_path,
    )

    updated = update_customer_profile(
        "guest-browser",
        {"phone": "+380635236801"},
        store_path=customer_path,
    )
    assert updated["phone"] == "+380635236801"


def test_otp_verify_send_allows_own_provider_phone_with_tg_duplicate(tmp_path, monkeypatch):
    from bot import otp_verification
    from bot.order_store import update_provider_profile

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    otp_path = tmp_path / "otp_codes.json"
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)
    monkeypatch.setattr(otp_verification, "_default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr(otp_verification, "_generate_otp_code", lambda: "112233")
    monkeypatch.setattr(otp_verification, "_send_telegram_otp", lambda chat_id, code, **kwargs: 829741830)
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")

    update_customer_profile(
        "tg-829741830",
        {"name": "PowerGear", "phone": "+380635236801", "city": "Ужгород"},
        store_path=customer_path,
    )
    update_customer_profile(
        "guest-browser",
        {"name": "PowerGear", "city": "Ужгород"},
        store_path=customer_path,
    )
    update_provider_profile(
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
        store_path=provider_path,
    )

    sent = otp_verification.send_customer_verification_code(
        "guest-browser",
        "telegram",
        phone="+380635236801",
        customer_store_path=customer_path,
    )
    assert sent["channel"] == "telegram"


def test_sync_provider_verification_from_verified_client(tmp_path, monkeypatch):
    from bot.order_store import (
        is_provider_verified,
        load_customer_profiles,
        save_customer_profiles,
        sync_linked_provider_phone_verification_from_customer,
        update_provider_profile,
    )

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)

    update_customer_profile(
        "tg-829741830",
        {
            "name": "PowerGear",
            "phone": "+380635236801",
            "city": "Ужгород",
            "linkedProviderId": "provider-tg-829741830",
        },
        store_path=customer_path,
    )
    profiles = load_customer_profiles(customer_path)
    for profile in profiles:
        if str(profile.get("id") or "") != "tg-829741830":
            continue
        profile["verificationStatus"] = "verified"
        verification = profile.get("verification") if isinstance(profile.get("verification"), dict) else {}
        verification["phone"] = True
        profile["verification"] = verification
    save_customer_profiles(profiles, customer_path)
    update_provider_profile(
        "provider-tg-829741830",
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
        store_path=provider_path,
    )

    synced = sync_linked_provider_phone_verification_from_customer(
        "provider-tg-829741830",
        store_path=provider_path,
        customer_store_path=customer_path,
    )
    assert synced is not None
    assert is_provider_verified(synced)


def test_go_online_inherits_verified_customer_phone(tmp_path, monkeypatch):
    from bot.order_store import (
        is_provider_verified,
        load_customer_profiles,
        save_customer_profiles,
        update_provider_presence,
        update_provider_profile,
    )

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    monkeypatch.setattr("bot.order_store._default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)

    update_customer_profile(
        "tg-99",
        {
            "name": "Партнер",
            "phone": "+380501112233",
            "city": "Ужгород",
            "linkedProviderId": "provider-tg-99",
        },
        store_path=customer_path,
    )
    profiles = load_customer_profiles(customer_path)
    for profile in profiles:
        if str(profile.get("id") or "") != "tg-99":
            continue
        profile["verificationStatus"] = "verified"
        verification = profile.get("verification") if isinstance(profile.get("verification"), dict) else {}
        verification["phone"] = True
        profile["verification"] = verification
    save_customer_profiles(profiles, customer_path)

    update_provider_profile(
        "provider-tg-99",
        {
            "name": "Партнер",
            "phone": "+380501112233",
            "city": "Ужгород",
            "vehicle": "Ford Transit",
            "plate": "АА1234ВВ",
            "specialties": ["tow"],
            "serviceRadiusKm": 15,
            "registeredAt": "2026-08-12T12:00:00Z",
        },
        store_path=provider_path,
    )

    online = update_provider_presence(
        "provider-tg-99",
        {"status": "online", "location": {"lat": 48.63, "lng": 22.27}},
        store_path=provider_path,
    )
    assert online["status"] == "online"
    assert is_provider_verified(online)


def test_duplicate_provider_phone_registration_rejected(tmp_path):
    from bot.order_store import update_provider_profile

    provider_path = tmp_path / "providers.json"
    # Empty file so load_providers does not fall back to seeded demo partners.
    provider_path.write_text("[]", encoding="utf-8")
    update_provider_profile(
        "provider-a",
        {
            "name": "Партнер А",
            "phone": "+380931112233",
            "city": "Ужгород",
            "vehicle": "Ford Transit",
            "plate": "АА1234ВВ",
            "specialties": ["tow"],
            "serviceRadiusKm": 15,
            "registeredAt": "2026-08-12T12:00:00Z",
        },
        store_path=provider_path,
    )

    with pytest.raises(ValueError, match="phone_already_registered"):
        update_provider_profile(
            "provider-b",
            {
                "name": "Партнер Б",
                "phone": "+380931112233",
                "city": "Львів",
                "vehicle": "Mercedes Sprinter",
                "plate": "ВС5678АА",
                "specialties": ["battery"],
                "serviceRadiusKm": 10,
                "registeredAt": "2026-08-12T12:05:00Z",
            },
            store_path=provider_path,
        )


def test_provider_registration_links_customer_for_phone_login_restore(tmp_path, monkeypatch):
    from bot.order_store import (
        build_user_account_status,
        find_registered_customer_by_phone,
        update_provider_profile,
    )

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    monkeypatch.setattr("bot.order_store._default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)

    update_customer_profile(
        "guest-vitaliy",
        {"name": "Віталій", "phone": "+380661007434", "city": "Ужгород"},
        store_path=customer_path,
    )
    update_provider_profile(
        "provider-guest-vitaliy",
        {
            "name": "Віталій",
            "phone": "+380661007434",
            "city": "Ужгород",
            "vehicle": "Volkswagen Crafter",
            "plate": "BX5874HX",
            "specialties": ["tow", "fuel"],
            "serviceRadiusKm": 15,
        },
        store_path=provider_path,
    )

    restored = find_registered_customer_by_phone("+380661007434")
    assert restored is not None
    assert restored["id"] == "guest-vitaliy"

    status = build_user_account_status("guest-vitaliy")
    assert status["providerRegistered"] is True
    assert status["linkedProviderId"] == "provider-guest-vitaliy"


def test_ensure_linked_provider_profile_creates_registered_row_for_verified_customer(tmp_path, monkeypatch):
    from bot.order_store import (
        ensure_linked_provider_profile,
        get_provider_profile,
        build_user_account_status,
    )

    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    monkeypatch.setattr("bot.order_store._default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr("bot.order_store._default_provider_store_path", lambda: provider_path)
    monkeypatch.setenv("POMICH_STORAGE_BACKEND", "json")

    update_customer_profile(
        "tg-829741830",
        {
            "name": "Віталій",
            "phone": "+380661007434",
            "city": "Ужгород",
            "preferredRole": "provider",
            "linkedProviderId": "provider-tg-829741830",
            "rolesRegistered": ["customer", "provider"],
        },
        store_path=customer_path,
    )
    from bot.order_store import load_customer_profiles, save_customer_profiles

    profiles = load_customer_profiles(customer_path)
    for profile in profiles:
        if str(profile.get("id")) == "tg-829741830":
            profile["verificationStatus"] = "verified"
            profile["verification"] = {"phone": True}
    save_customer_profiles(profiles, customer_path)
    assert get_provider_profile("provider-tg-829741830", provider_path) is None

    ensured = ensure_linked_provider_profile("tg-829741830", provider_path, customer_path)
    assert ensured is not None
    assert ensured["id"] == "provider-tg-829741830"
    assert ensured.get("registeredAt")
    assert ensured["name"] == "Віталій"
    assert ensured["phone"] == "+380661007434"
    assert ensured["verificationStatus"] == "verified"

    loaded = get_provider_profile("provider-tg-829741830", provider_path)
    assert loaded is not None
    assert loaded.get("registeredAt")
    # Defaults are monkeypatched — status must see the same provider JSON store.
    status = build_user_account_status("tg-829741830")
    assert status["providerRegistered"] is True
    assert status["linkedProviderId"] == "provider-tg-829741830"


def test_guest_does_not_inherit_verification_from_tg_profile_by_phone(tmp_path, monkeypatch):
    from bot import otp_verification
    from bot.order_store import get_customer_profile

    store_path = tmp_path / "customers.json"
    otp_path = tmp_path / "otp_codes.json"
    monkeypatch.setattr("bot.order_store._default_customer_store_path", lambda: store_path)
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")
    monkeypatch.setenv("POMICH_RUNTIME", "dev")
    monkeypatch.setattr(otp_verification, "_default_otp_store_path", lambda: otp_path)
    monkeypatch.setattr(otp_verification, "_generate_otp_code", lambda: "654321")
    monkeypatch.setattr(otp_verification, "_send_telegram_otp", lambda chat_id, code, **kwargs: None)

    # Guest may hold the same phone before becoming a registered client (placeholder name).
    update_customer_profile(
        "guest-browser-1",
        {"phone": "+380661007434"},
        store_path=store_path,
    )
    update_customer_profile(
        "tg-829741830",
        {"name": "Vitaliy", "phone": "+380661007434"},
        store_path=store_path,
    )
    otp_verification.send_customer_verification_code("tg-829741830", "telegram", customer_store_path=store_path)
    otp_verification.confirm_customer_verification_code("tg-829741830", "654321", customer_store_path=store_path)

    loaded = get_customer_profile("guest-browser-1", store_path=store_path)
    # Security: a phone typed into another row is not proof of owning it. The guest
    # confirms the number itself or logs in to the verified account by phone OTP.
    assert loaded["verificationStatus"] != "verified"


def test_default_customer_profile_has_empty_city(tmp_path):
    from bot.order_store import get_customer_profile

    profile = get_customer_profile("guest-new-user", store_path=tmp_path / "customers.json")
    assert profile["city"] == ""


def test_customer_profile_persists_vehicle(tmp_path):
    store_path = tmp_path / "customers.json"
    updated = update_customer_profile(
        "tg-vehicle-test",
        {"name": "Driver", "phone": "+380671234567", "vehicle": "Toyota Corolla"},
        store_path=store_path,
    )
    assert updated["vehicle"] == "Toyota Corolla"

    from bot.order_store import get_customer_profile

    loaded = get_customer_profile("tg-vehicle-test", store_path=store_path)
    assert loaded["vehicle"] == "Toyota Corolla"


def test_resolve_provider_telegram_user_id_from_linked_customer(tmp_path):
    customer_store = tmp_path / "customers.json"
    update_customer_profile(
        "tg-998877",
        {"name": "Partner", "phone": "+380679998877", "linkedProviderId": "provider-tg-998877"},
        store_path=customer_store,
    )

    assert resolve_provider_telegram_user_id("provider-tg-998877", customer_store_path=customer_store) == "998877"


def test_partner_telegram_user_ids_for_cancelled_order(tmp_path):
    order_store = tmp_path / "orders.json"
    offer_store = tmp_path / "offers.json"
    customer_store = tmp_path / "customers.json"
    update_customer_profile(
        "tg-445566",
        {"name": "Partner", "phone": "+380671112244", "linkedProviderId": "provider-tg-445566"},
        store_path=customer_store,
    )
    order = save_order({"service": "tow", "status": "searching"}, store_path=order_store)
    save_offers([
        {
            "id": "OF-1",
            "orderId": order["id"],
            "providerId": "provider-tg-445566",
            "status": "pending",
            "distanceKm": 1.2,
            "createdAt": "2026-08-12T12:00:00Z",
            "expiresAt": "2026-08-12T12:00:20Z",
        }
    ], store_path=offer_store)

    telegram_ids = partner_telegram_user_ids_for_order(
        order["id"],
        order,
        customer_store_path=customer_store,
        offer_store_path=offer_store,
    )
    assert telegram_ids == ["445566"]


def test_enrich_order_for_client_fills_provider_name_and_price(tmp_path):
    provider_store = tmp_path / "providers.json"
    save_providers([
        {
            "id": "provider-tg-123",
            "name": "Олександр",
            "rating": 4.9,
            "vehicle": "Volkswagen Transporter",
            "plate": "AO 1248 CH",
            "phone": "+380671112233",
            "telegram": "pomich_help_bot",
            "status": "busy",
            "etaMinutes": 12,
            "location": {"lat": 48.632, "lng": 22.271},
            "specialties": ["tow"],
            "serviceRadiusKm": 15,
            "verificationStatus": "verified",
        }
    ], store_path=provider_store)

    enriched = enrich_order_for_client(
        {
            "id": "PM-1",
            "status": "accepted",
            "assignedProviderId": "provider-tg-123",
            "partnerProposedPrice": 1500,
        },
        provider_store_path=provider_store,
    )

    assert enriched["providerName"] == "Олександр"
    assert enriched["assignedProvider"]["name"] == "Олександр"
    assert enriched["partnerProposedPrice"] == 1500


def test_enrich_order_for_client_prefers_stored_location_on_completed(tmp_path):
    provider_store = tmp_path / "providers.json"
    save_providers([
        {
            "id": "provider-tg-55",
            "name": "Partner",
            "rating": 5.0,
            "vehicle": "Van",
            "plate": "AA 0001 BB",
            "phone": "+380671112233",
            "telegram": "pomich_help_bot",
            "status": "online",
            "etaMinutes": 8,
            "location": {"lat": 48.7, "lng": 22.4},
            "specialties": ["mechanic"],
            "serviceRadiusKm": 15,
            "verificationStatus": "verified",
        }
    ], store_path=provider_store)

    enriched = enrich_order_for_client(
        {
            "id": "PM-55",
            "status": "completed",
            "assignedProviderId": "provider-tg-55",
            "customerCoordinates": {"lat": 48.62, "lng": 22.28},
            "assignedProvider": {
                "id": "provider-tg-55",
                "name": "Partner",
                "location": {"lat": 48.625, "lng": 22.29},
                "distanceKm": 0.5,
            },
        },
        provider_store_path=provider_store,
    )

    assert enriched["assignedProvider"]["location"] == {"lat": 48.625, "lng": 22.29}
    assert enriched["assignedProvider"]["distanceKm"] == 0.5


def test_cancel_order_releases_assigned_provider(tmp_path):
    order_store = tmp_path / "orders.json"
    provider_store = tmp_path / "providers.json"
    offer_store = tmp_path / "offers.json"
    save_providers([
        {
            "id": "provider-tg-777",
            "name": "Partner",
            "rating": 4.8,
            "vehicle": "Van",
            "plate": "AA 1111 BB",
            "phone": "+380671112233",
            "telegram": "pomich_help_bot",
            "status": "busy",
            "assignedOrderId": "PM-777",
            "lastSeenAt": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
            "etaMinutes": 10,
            "location": {"lat": 48.62, "lng": 22.28},
            "specialties": ["tow"],
            "serviceRadiusKm": 15,
            "verificationStatus": "verified",
        }
    ], store_path=provider_store)
    save_order(
        {
            "id": "PM-777",
            "service": "tow",
            "status": "accepted",
            "assignedProviderId": "provider-tg-777",
        },
        store_path=order_store,
    )

    updated = update_order_status(
        "PM-777",
        "cancelled",
        store_path=order_store,
        provider_store_path=provider_store,
        offer_store_path=offer_store,
    )

    assert updated is not None
    assert updated["status"] == "cancelled"
    provider = load_providers(provider_store)[0]
    assert provider["status"] == "online"
    assert "assignedOrderId" not in provider


def test_save_order_normalizes_customer_comment(tmp_path):
    store_path = tmp_path / "orders.json"

    order = save_order({
        "service": "tow",
        "comment": "  Авто біля входу  ",
    }, store_path=store_path)

    assert order["customerComment"] == "Авто біля входу"
    assert "comment" not in load_orders(store_path)[0]


def test_save_order_truncates_long_customer_comment(tmp_path):
    store_path = tmp_path / "orders.json"
    long_text = "а" * 600

    order = save_order({"service": "tow", "customerComment": long_text}, store_path=store_path)

    assert len(order["customerComment"]) == 500


def test_provider_offer_hides_customer_comment_until_assignment(tmp_path):
    order_path = tmp_path / "orders.json"
    offer_path = tmp_path / "offers.json"
    provider_path = tmp_path / "providers.json"
    pickup = {"lat": 48.6208, "lng": 22.2879}

    save_providers([_provider("p1", 48.6218, 22.2879)], provider_path)
    order = save_order({
        "service": "tow",
        "status": "searching",
        "customerLocation": "вул. Швабська",
        "customerCoordinates": pickup,
        "customerComment": "Паркінг -1, біля ліфта",
    }, store_path=order_path)

    dispatch_order(order["id"], order_path, provider_path, offer_path)
    offers = get_provider_offers("p1", order_path, offer_path)

    assert len(offers) == 1
    # The comment may describe the exact spot: only the assigned partner reads it.
    assert "customerComment" not in offers[0]


def test_list_orders_for_customer_matches_id_and_telegram_chat(tmp_path, monkeypatch):
    from bot import order_store
    from bot.order_store import list_orders_for_customer

    order_path = tmp_path / "orders.json"
    customer_path = tmp_path / "customers.json"
    monkeypatch.setattr(order_store, "_default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr(order_store, "_default_store_path", lambda: order_path)

    update_customer_profile(
        "tg-829741830",
        {"name": "Віталій", "phone": "+380661007434", "city": "Ужгород"},
        store_path=customer_path,
    )
    # Phone-linked history is shown only after the caller proved the number (OTP).
    profiles = order_store.load_customer_profiles(customer_path)
    for item in profiles:
        if item.get("id") == "tg-829741830":
            item["verificationStatus"] = "verified"
            item["verification"] = {"phone": True}
    # Legacy guest row with same phone (pre-uniqueness era / imported data).
    profiles.append(
        {
            "id": "guest-old",
            "name": "Віталій",
            "phone": "+380661007434",
            "city": "Ужгород",
            "verificationStatus": "verified",
        }
    )
    order_store.save_customer_profiles(profiles, customer_path)

    save_order(
        {"service": "tow", "status": "completed", "customerId": "guest-old"},
        store_path=order_path,
    )
    save_order(
        {
            "service": "mechanic",
            "status": "cancelled",
            "customerId": "tg-829741830",
            "chatId": "829741830",
        },
        store_path=order_path,
    )
    save_order(
        {"service": "fuel", "status": "searching", "customerId": "someone-else"},
        store_path=order_path,
    )

    history = list_orders_for_customer(
        "tg-829741830",
        store_path=order_path,
        customer_store_path=customer_path,
        limit=20,
    )
    ids = {item["id"] for item in history}
    assert len(history) == 2
    assert len(ids) == 2


def test_customer_orders_endpoint_returns_history(monkeypatch, tmp_path):
    from bot import order_store
    from bot.fastapi_app import app
    from fastapi.testclient import TestClient

    order_path = tmp_path / "orders.json"
    customer_path = tmp_path / "customers.json"
    monkeypatch.setenv("POMICH_RUNTIME", "dev")
    monkeypatch.setenv("POMICH_CUSTOMER_SESSION_SECRET", "test-customer-secret-for-cabinet-history")
    monkeypatch.setattr(order_store, "_default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr(order_store, "_default_store_path", lambda: order_path)

    client = TestClient(app)
    session = client.post("/api/auth/customer/guest/session", json={"customerId": "guest-cabinet-1"})
    assert session.status_code == 200
    token = session.json()["accessToken"]
    customer_id = session.json()["customerId"]

    save_order(
        {"service": "tow", "status": "completed", "customerId": customer_id},
        store_path=order_path,
    )

    response = client.get(
        f"/api/customers/{customer_id}/orders?limit=10",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 1
    assert body[0]["customerId"] == customer_id
    assert body[0]["service"] == "tow"

def test_provider_public_reviews_from_completed_orders(tmp_path):
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    save_providers(
        [
            {
                "id": "p-public",
                "name": "Public partner",
                "rating": 4.5,
                "ratingCount": 2,
                "status": "online",
                "specialties": ["tow"],
            }
        ],
        provider_path,
    )
    save_order(
        {
            "id": "o1",
            "service": "tow",
            "status": "completed",
            "assignedProviderId": "p-public",
            "customerReview": {"rating": 5, "comment": "Great", "at": "2026-08-01T10:00:00"},
        },
        store_path=order_path,
    )
    save_order(
        {
            "id": "o2",
            "service": "fuel",
            "status": "completed",
            "assignedProviderId": "p-public",
            "customerReview": {"rating": 4, "comment": "", "at": "2026-07-01T10:00:00"},
        },
        store_path=order_path,
    )
    save_order(
        {
            "id": "o3",
            "service": "tow",
            "status": "searching",
            "assignedProviderId": "p-public",
            "customerReview": {"rating": 1, "comment": "should ignore"},
        },
        store_path=order_path,
    )

    reviews = list_provider_public_reviews("p-public", store_path=order_path)
    assert len(reviews) == 2
    assert reviews[0]["rating"] == 5
    assert reviews[0]["comment"] == "Great"

    card = get_provider_public_card("p-public", store_path=order_path, provider_store_path=provider_path)
    assert card is not None
    assert card["name"] == "Public partner"
    assert len(card["reviews"]) == 2


def test_merge_directory_providers_preserves_other_cities(tmp_path):
    store_path = tmp_path / "providers.json"
    save_providers(
        [
            {"id": "dispatch-1", "name": "Partner", "providerKind": "dispatch", "city": "Ужгород"},
            {"id": "uzh-a", "name": "STO A", "providerKind": "directory", "city": "Ужгород", "location": {"lat": 48.62, "lng": 22.28}},
        ],
        store_path,
    )

    result = merge_directory_providers(
        [{"id": "lviv-a", "name": "STO Lviv", "city": "Львів", "location": {"lat": 49.84, "lng": 24.03}}],
        store_path,
    )

    providers = {item["id"]: item for item in load_providers(store_path)}
    assert result["added"] == 1
    assert "uzh-a" in providers
    assert "lviv-a" in providers
    assert providers["dispatch-1"]["providerKind"] == "dispatch"


def test_switching_preferred_role_to_customer_reuses_partner_profile(tmp_path, monkeypatch):
    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    monkeypatch.setenv("POMICH_CUSTOMER_STORE_PATH", str(customer_path))
    monkeypatch.setenv("POMICH_PROVIDER_STORE_PATH", str(provider_path))

    from bot.order_store import (
        get_customer_profile,
        set_user_preferred_role,
        update_customer_profile,
        update_provider_profile,
    )

    customer_id = "tg-role-switch"
    provider_id = f"provider-{customer_id}"
    update_customer_profile(customer_id, {"preferredRole": "provider", "linkedProviderId": provider_id})
    update_provider_profile(
        provider_id,
        {
            "name": "Іван Партнер",
            "phone": "+380671998877",
            "vehicle": "Ford Transit",
            "plate": "AO 1111 AA",
            "specialties": ["tow"],
            "city": "Ужгород",
        },
        store_path=provider_path,
    )

    status = set_user_preferred_role(customer_id, "customer")
    profile = get_customer_profile(customer_id)

    assert status["clientRegistered"] is True
    assert status["providerRegistered"] is True
    assert "customer" in status["rolesRegistered"]
    assert "provider" in status["rolesRegistered"]
    assert profile["name"] == "Іван Партнер"
    assert "+380671998877" in str(profile.get("phone") or "")


def test_role_switch_claims_guest_phone_and_rebinds_orders(tmp_path, monkeypatch):
    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    order_path = tmp_path / "orders.json"
    provider_path.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("POMICH_CUSTOMER_STORE_PATH", str(customer_path))
    monkeypatch.setenv("POMICH_PROVIDER_STORE_PATH", str(provider_path))
    monkeypatch.setenv("POMICH_ORDER_STORE_PATH", str(order_path))

    from bot.order_store import (
        get_customer_profile,
        list_orders_for_customer,
        save_order,
        set_user_preferred_role,
        update_customer_profile,
        update_provider_profile,
    )

    guest_id = "guest-old-rides"
    customer_id = "tg-history-fix"
    provider_id = f"provider-{customer_id}"
    shared_phone = "+380671556677"
    update_customer_profile(
        guest_id,
        {"name": "Guest", "phone": shared_phone, "city": "Ужгород"},
        store_path=customer_path,
    )
    update_customer_profile(
        customer_id,
        {"preferredRole": "provider", "linkedProviderId": provider_id},
        store_path=customer_path,
    )
    update_provider_profile(
        provider_id,
        {
            "name": "Partner",
            "phone": shared_phone,
            "vehicle": "Van",
            "plate": "AO 2222 BB",
            "specialties": ["tow"],
            "city": "Ужгород",
        },
        store_path=provider_path,
    )
    saved = save_order(
        {"service": "tow", "status": "completed", "customerId": guest_id},
        store_path=order_path,
    )

    status = set_user_preferred_role(customer_id, "customer")
    profile = get_customer_profile(customer_id)
    guest = get_customer_profile(guest_id)

    assert status["clientRegistered"] is True
    assert "380671556677" in "".join(ch for ch in str(profile.get("phone") or "") if ch.isdigit())
    assert not str(guest.get("phone") or "").strip()
    history = list_orders_for_customer(
        customer_id,
        store_path=order_path,
        customer_store_path=customer_path,
    )
    assert any(item.get("id") == saved["id"] for item in history)
    rebound = next(item for item in history if item.get("id") == saved["id"])
    assert rebound.get("customerId") == customer_id


def test_history_aliases_use_linked_provider_phone_when_profile_phoneless(tmp_path, monkeypatch):
    customer_path = tmp_path / "customers.json"
    provider_path = tmp_path / "providers.json"
    order_path = tmp_path / "orders.json"
    provider_path.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("POMICH_CUSTOMER_STORE_PATH", str(customer_path))
    monkeypatch.setenv("POMICH_PROVIDER_STORE_PATH", str(provider_path))

    from bot import order_store
    from bot.order_store import (
        list_orders_for_customer,
        save_order,
        update_customer_profile,
        update_provider_profile,
    )

    monkeypatch.setattr(order_store, "_default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr(order_store, "_default_store_path", lambda: order_path)
    monkeypatch.setattr(order_store, "_default_provider_store_path", lambda: provider_path)

    customer_id = "tg-phoneless"
    provider_id = f"provider-{customer_id}"
    shared_phone = "+380509998877"
    update_customer_profile(
        customer_id,
        {"name": "Partner", "linkedProviderId": provider_id, "rolesRegistered": ["provider", "customer"]},
        store_path=customer_path,
    )
    update_provider_profile(
        provider_id,
        {
            "name": "Partner",
            "phone": shared_phone,
            "vehicle": "Van",
            "plate": "AO 3333 CC",
            "specialties": ["mechanic"],
            "city": "Ужгород",
        },
        store_path=provider_path,
    )
    # The caller proved its number by OTP; only then phone-linked rows join its history.
    proven = order_store.load_customer_profiles(customer_path)
    for item in proven:
        if item.get("id") == customer_id:
            item["verificationStatus"] = "verified"
            item["verification"] = {"phone": True}
    order_store.save_customer_profiles(proven, customer_path)
    # Guest row keeps the same phone (legacy duplicate); tg row has no phone persisted.
    profiles = order_store.load_customer_profiles(customer_path)
    profiles.append(
        {
            "id": "guest-legacy",
            "name": "Legacy",
            "phone": shared_phone,
            "city": "Ужгород",
            "verificationStatus": "verified",
            "rolesRegistered": ["customer"],
        }
    )
    order_store.save_customer_profiles(profiles, customer_path)
    saved = save_order(
        {"service": "mechanic", "status": "completed", "customerId": "guest-legacy"},
        store_path=order_path,
    )

    history = list_orders_for_customer(
        customer_id,
        store_path=order_path,
        customer_store_path=customer_path,
    )
    assert any(item.get("id") == saved["id"] for item in history)


def test_guest_cannot_claim_telegram_canonical_phone(tmp_path, monkeypatch):
    customer_path = tmp_path / "customers.json"
    monkeypatch.setenv("POMICH_CUSTOMER_STORE_PATH", str(customer_path))

    from bot import order_store
    from bot.order_store import _claim_conflicting_guest_phone, get_customer_profile

    monkeypatch.setattr(order_store, "_default_customer_store_path", lambda: customer_path)

    shared = "+380671112233"
    order_store.save_customer_profiles(
        [
            {
                "id": "tg-owner",
                "name": "Owner",
                "phone": shared,
                "verificationStatus": "verified",
                "rolesRegistered": ["customer"],
            },
            {"id": "guest-thief", "name": "Guest", "rolesRegistered": ["customer"]},
        ],
        customer_path,
    )

    claimed = _claim_conflicting_guest_phone("guest-thief", shared, customer_path)
    assert claimed is False
    owner = get_customer_profile("tg-owner", customer_path)
    assert "380671112233" in "".join(ch for ch in str(owner.get("phone") or "") if ch.isdigit())


def test_submit_order_review_allows_history_alias_customer(tmp_path, monkeypatch):
    customer_path = tmp_path / "customers.json"
    order_path = tmp_path / "orders.json"
    provider_path = tmp_path / "providers.json"
    provider_path.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("POMICH_CUSTOMER_STORE_PATH", str(customer_path))
    monkeypatch.setenv("POMICH_PROVIDER_STORE_PATH", str(provider_path))
    monkeypatch.setenv("POMICH_ORDER_STORE_PATH", str(order_path))

    from bot import order_store
    from bot.order_store import save_order, submit_order_review

    monkeypatch.setattr(order_store, "_default_customer_store_path", lambda: customer_path)
    monkeypatch.setattr(order_store, "_default_store_path", lambda: order_path)

    order_store.save_customer_profiles(
        [
            {
                "id": "tg-reviewer",
                "name": "Client",
                "phone": "+380501112233",
                "verificationStatus": "verified",
                "rolesRegistered": ["customer"],
            },
            {
                "id": "guest-old",
                "name": "Legacy",
                "phone": "+380501112233",
                "rolesRegistered": ["customer"],
            },
        ],
        customer_path,
    )
    saved = save_order(
        {"service": "tow", "status": "completed", "customerId": "guest-old"},
        store_path=order_path,
    )

    reviewed = submit_order_review(
        saved["id"],
        author_role="customer",
        rating=5,
        comment="ok",
        author_id="tg-reviewer",
        store_path=order_path,
        customer_store_path=customer_path,
    )
    assert reviewed.get("customerReview", {}).get("rating") == 5


def test_assigned_provider_position_exposes_freshness_and_hides_stale_eta(tmp_path):
    providers = tmp_path / "providers.json"
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    old = (now - timedelta(seconds=65)).isoformat() + "Z"
    fresh = now.isoformat() + "Z"
    provider = {"id": "gps-partner", "name": "Partner", "status": "busy", "location": {"lat": 48.63, "lng": 22.29},
        "lastSeenAt": old, "lastLocationAt": old}
    save_providers([provider], providers)
    order = {"id": "PM-GPS", "status": "en_route", "assignedProviderId": "gps-partner",
        "customerCoordinates": {"lat": 48.62, "lng": 22.28}}
    result = enrich_order_for_client(order, providers)["assignedProvider"]
    assert result["stale"] is True
    assert result["lastLocationAt"] == old
    assert result["etaMinutes"] is None
    provider.update(lastSeenAt=fresh, lastLocationAt=fresh)
    save_providers([provider], providers)
    result = enrich_order_for_client(order, providers)["assignedProvider"]
    assert result["stale"] is False
    assert result["etaSource"] == "approximate"
    assert result["etaMinutes"] >= 1
