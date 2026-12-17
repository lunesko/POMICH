"""SEC-003: a Telegram OTP proves a phone only if Telegram shared that number as the user's own contact."""

from __future__ import annotations

import pytest

from bot import order_store, otp_verification
from bot.telegram_bot import handle_update
from tests.helpers import use_temp_store


class _Bot:
    kind = "customer"

    def __init__(self) -> None:
        self.sent: list[tuple] = []

    def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        return {"ok": True, "result": {"message_id": 1}}


@pytest.fixture
def otp_env(monkeypatch, tmp_path):
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setattr(otp_verification, "_default_otp_store_path", lambda: tmp_path / "otp.json")
    monkeypatch.setattr(otp_verification, "_generate_otp_code", lambda: "123456")
    sent: list[str] = []
    monkeypatch.setattr(otp_verification, "_send_telegram_otp", lambda chat_id, code, **kw: sent.append(str(chat_id)) or 1)
    monkeypatch.setenv("POMICH_OTP_SECRET", "test-otp-secret")
    monkeypatch.setenv("POMICH_OTP_REQUIRE_TELEGRAM_CONTACT", "1")
    return sent


def _contact_update(sender: int, contact_owner: int, phone: str) -> dict:
    return {"message": {"chat": {"id": sender}, "from": {"id": sender, "first_name": "U"},
                        "contact": {"user_id": contact_owner, "phone_number": phone}}}


def test_typed_phone_without_shared_contact_is_not_verified(otp_env) -> None:
    order_store.update_customer_profile("tg-501", {"name": "Typist", "phone": "+380671234500"})
    with pytest.raises(otp_verification.OtpVerificationError) as error:
        otp_verification.send_customer_verification_code("tg-501", "telegram")
    assert error.value.code == "telegram_contact_required"
    assert otp_env == []


def test_forwarded_foreign_contact_is_rejected(otp_env) -> None:
    bot = _Bot()
    result = handle_update(_contact_update(501, 777, "+380671234500"), bot, bot_kind="customer")
    assert result["type"] == "contact_rejected"
    assert not order_store.get_customer_profile("tg-501").get("telegramContactPhone")


def test_own_shared_contact_allows_the_code(otp_env) -> None:
    bot = _Bot()
    assert handle_update(_contact_update(502, 502, "380671234502"), bot, bot_kind="customer")["type"] == "contact_saved"
    order_store.update_customer_profile("tg-502", {"name": "Owner", "phone": "+380671234502"})
    response = otp_verification.send_customer_verification_code("tg-502", "telegram")
    assert response["sent"] is True
    assert otp_env == ["502"]


def test_shared_contact_for_another_number_does_not_verify_a_typed_one(otp_env) -> None:
    bot = _Bot()
    handle_update(_contact_update(503, 503, "+380671234503"), bot, bot_kind="customer")
    order_store.update_customer_profile("tg-503", {"name": "Owner", "phone": "+380671234599"})
    with pytest.raises(otp_verification.OtpVerificationError) as error:
        otp_verification.send_customer_verification_code("tg-503", "telegram")
    assert error.value.code == "telegram_contact_required"


def test_codes_per_phone_are_capped_per_day(otp_env, monkeypatch) -> None:
    monkeypatch.setenv("POMICH_OTP_REQUIRE_TELEGRAM_CONTACT", "0")
    monkeypatch.setenv("POMICH_OTP_MAX_SENDS_PER_PHONE_PER_DAY", "2")
    monkeypatch.setattr(otp_verification, "OTP_SEND_COOLDOWN_SECONDS", 0)
    for index in range(2):
        order_store.update_customer_profile(f"tg-60{index}", {"name": "U", "phone": "+380671230000" if index == 0 else "+380671230001"})
    order_store.update_customer_profile("tg-600", {"phone": "+380671230000"})
    otp_verification.send_customer_verification_code("tg-600", "telegram")
    # a second account asks for a code to the same number
    order_store.update_customer_profile("tg-601", {"phone": "+380671230009"})
    first = otp_verification._enforce_daily_phone_limit("+380671230000")
    assert first is None
    with pytest.raises(otp_verification.OtpVerificationError) as error:
        otp_verification._enforce_daily_phone_limit("+380671230000")
    assert error.value.code == "rate_limit_exceeded"


def test_forwarded_own_contact_is_not_fresh_phone_proof(otp_env):
    update = _contact_update(504, 504, "+380671234504")
    update["message"]["forward_origin"] = {"type": "user", "date": 1, "sender_user": {"id": 504}}
    assert handle_update(update, _Bot(), bot_kind="customer")["type"] == "contact_rejected"
    assert not order_store.get_customer_profile("tg-504").get("telegramContactPhone")


def test_phone_deep_link_requests_contact(otp_env):
    bot = _Bot()
    update = {"message": {"chat": {"id": 501}, "from": {"id": 501}, "text": "/start phone"}}
    assert handle_update(update, bot, bot_kind="customer")["type"] == "contact_request"
    assert bot.sent[-1][2]["reply_markup"]["keyboard"][0][0]["request_contact"]


def test_guest_can_receive_code_after_sharing_contact_without_typing_in_bot(otp_env):
    handle_update(_contact_update(506, 506, "380671234506"), _Bot(), bot_kind="customer")
    order_store.update_customer_profile("guest-web-506", {"name": "Guest", "phone": "+380671234506"})
    response = otp_verification.send_customer_verification_code("guest-web-506", "telegram")
    assert response["sent"] is True
    assert otp_env == ["506"]


def test_chat_uses_authenticated_username_not_provider_input(otp_env):
    order_store.save_providers([{"id": "provider-tg-507", "telegram": "@unrelated_user"}])
    order = {"assignedProviderId": "provider-tg-507", "status": "accepted"}
    assert not order_store.enrich_order_for_client(order)["assignedProvider"].get("telegram")
    order_store.upsert_telegram_customer_profile({"id": 507, "username": "real_partner"}, bot_kind="provider")
    assert order_store.enrich_order_for_client(order)["assignedProvider"]["telegram"] == "real_partner"
