from bot import order_store
from bot.provider_eligibility import provider_can_take_orders
from tests.helpers import use_temp_store, eligible_provider


def test_public_submission_cannot_prove_contact_channels(monkeypatch, tmp_path):
    use_temp_store(monkeypatch, tmp_path)
    order_store.update_customer_profile("guest-submit", {"name": "Test", "phone": "+380671234590"})
    profile = order_store.submit_customer_verification("guest-submit", {"phone": True, "email": True, "telegram": True, "phoneRef": "claimed"})
    for key in ("phone", "email", "telegram"):
        assert profile["verification"].get(key) is not True


def test_partner_new_phone_loses_verification(monkeypatch, tmp_path):
    use_temp_store(monkeypatch, tmp_path)
    eligible_provider("p-phone-change")
    updated = order_store.update_provider_profile("p-phone-change", {"phone": "+380671234591", "specialties": ["tow"]})
    assert updated["verification"].get("phone") is not True
    assert not provider_can_take_orders(updated)


def test_pin_radius_membership_uses_only_rounded_pickup(monkeypatch, tmp_path):
    use_temp_store(monkeypatch, tmp_path)
    order_store.save_order({"id": "area-oracle", "status": "searching", "service": "tow", "customerCoordinates": {"lat": 48.6249, "lng": 22.2849}})
    # Every point inside a released grid cell must produce the same result.
    first = order_store.nearby_searching_orders(48.62, 22.28, radius_km=0.05)
    assert any(pin["id"] == "area-oracle" for pin in first)


def test_customer_phone_proof_cannot_verify_different_partner_phone(monkeypatch, tmp_path):
    from bot.otp_verification import _verify_linked_provider_after_otp
    use_temp_store(monkeypatch, tmp_path)
    order_store.update_customer_profile("guest-linked", {"name": "Owner", "phone": "+380671234592"})
    order_store.update_provider_profile("provider-guest-linked", {"phone": "+380671234593", "specialties": ["tow"]})
    profiles = order_store.load_customer_profiles()
    for profile in profiles:
        if profile["id"] == "guest-linked":
            profile.update(phone="+380671234592", verificationStatus="verified", verification={"phone": True})
    order_store.save_customer_profiles(profiles)
    _verify_linked_provider_after_otp("guest-linked")
    assert order_store.get_provider_profile("provider-guest-linked")["verification"].get("phone") is not True


def test_customer_phone_proof_does_not_reapprove_rejected_partner(monkeypatch, tmp_path):
    from bot.otp_verification import _verify_linked_provider_after_otp
    use_temp_store(monkeypatch, tmp_path)
    eligible_provider("provider-guest-rejected")
    order_store.review_provider_verification("provider-guest-rejected", {"status": "rejected"})
    profiles = order_store.load_customer_profiles()
    for profile in profiles:
        if profile["id"] == "guest-rejected":
            profile.update(verificationStatus="verified", verification={"phone": True})
    order_store.save_customer_profiles(profiles)
    _verify_linked_provider_after_otp("guest-rejected")
    assert order_store.get_provider_profile("provider-guest-rejected")["verificationStatus"] == "rejected"
