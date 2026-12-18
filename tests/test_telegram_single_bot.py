"""Single physical transport must not collapse POMICH account roles."""

import json
import time
from unittest.mock import patch

import pytest

from bot.telegram_auth import verify_telegram_init_data_any_bot
from bot.telegram_bot import handle_update
from bot.telegram_config import (
    get_telegram_bot_configs, get_telegram_bot_token, get_telegram_otp_bot_token,
    get_telegram_web_app_url,
)
from tests.test_telegram_two_bots import _signed_init_data, FakeTelegramClient


@pytest.fixture
def shared(monkeypatch):
    monkeypatch.setenv("POMICH_TELEGRAM_SINGLE_BOT", "1")
    monkeypatch.setenv("TELEGRAM_PROVIDER_BOT_TOKEN", "222:retained")
    monkeypatch.setenv("TELEGRAM_CUSTOMER_BOT_TOKEN", "111:retiring")
    monkeypatch.setenv("WEB_APP_URL", "https://pomich.help")
    monkeypatch.delenv("TELEGRAM_CUSTOMER_WEB_APP_URL", raising=False)
    monkeypatch.delenv("TELEGRAM_PROVIDER_WEB_APP_URL", raising=False)


def test_both_routes_resolve_only_the_retained_physical_bot(shared):
    assert [(c.kind, c.username) for c in get_telegram_bot_configs()] == [("provider", "pomich_help_bot")]
    assert get_telegram_bot_token("customer") == get_telegram_bot_token("provider") == "222:retained"
    assert get_telegram_otp_bot_token("customer") == get_telegram_otp_bot_token("provider") == "222:retained"
    assert "role=customer" in get_telegram_web_app_url("customer")
    assert "role=provider" in get_telegram_web_app_url("provider")


def test_missing_retained_token_never_falls_back_to_old_bot(shared, monkeypatch):
    monkeypatch.delenv("TELEGRAM_PROVIDER_BOT_TOKEN")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "333:legacy")
    assert get_telegram_bot_configs() == []
    assert get_telegram_otp_bot_token("customer") is None


def test_signed_identity_has_no_implicit_role(shared):
    payload = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 42})}
    signed = _signed_init_data(payload, "222:retained")
    for hint in ("customer", "provider"):
        result = verify_telegram_init_data_any_bot(signed, hint)
        assert result["user"]["id"] == 42
        assert result["botKind"] is None
    with pytest.raises(ValueError):
        verify_telegram_init_data_any_bot(_signed_init_data(payload, "111:retiring"), "customer")


def test_generic_start_opens_both_roles_in_same_chat(shared):
    client = FakeTelegramClient("provider")
    update = {"message": {"chat": {"id": 42, "type": "private"}, "from": {"id": 42}, "text": "/start"}}
    with patch("bot.telegram_bot.upsert_telegram_customer_profile") as upsert:
        result = handle_update(update, client, bot_kind="provider")
    assert result["handled"]
    upsert.assert_called_once_with({"id": 42})
    buttons = [button["web_app"]["url"] for row in client.messages[0]["reply_markup"]["inline_keyboard"] for button in row]
    assert any("role=customer" in url for url in buttons)
    assert any("role=provider" in url for url in buttons)


def test_shared_bot_ignores_nonprivate_updates(shared):
    client = FakeTelegramClient("provider")
    update = {"message": {"chat": {"id": -10, "type": "group"}, "from": {"id": 42}, "text": "/start"}}
    with patch("bot.telegram_bot.upsert_telegram_customer_profile") as upsert:
        assert handle_update(update, client, bot_kind="provider")["handled"]
    upsert.assert_not_called()
    assert client.messages == []


def test_legacy_otp_message_id_not_deleted_by_retained_bot(shared):
    from bot.otp_verification import _delete_stored_otp_telegram_message

    with patch("bot.otp_verification.threading.Thread") as thread:
        _delete_stored_otp_telegram_message({"telegramBotKind": "customer", "telegramChatId": "42", "telegramMessageId": 12})
    thread.assert_not_called()


def test_shared_webhooks_leave_only_the_retained_endpoint(shared, monkeypatch):
    from fastapi.testclient import TestClient
    from bot.fastapi_app import app

    monkeypatch.setenv("TELEGRAM_PROVIDER_WEBHOOK_SECRET", "test-current-secret")
    client = TestClient(app)
    with patch("bot.routers.telegram.handle_update", return_value={"handled": True}) as handler:
        for path in ("/api/telegram/customer/webhook", "/api/telegram/webhook"):
            assert client.post(path, json={}).status_code == 404
        assert client.post("/api/telegram/provider/webhook", json={}).status_code == 401
        handler.assert_not_called()
        response = client.post("/api/telegram/provider/webhook", json={}, headers={
            "X-Telegram-Bot-Api-Secret-Token": "test-current-secret"
        })
        assert response.status_code == 200
        handler.assert_called_once_with({}, bot_kind="provider")


def test_role_hint_does_not_change_existing_customer_session(shared):
    from fastapi import Response
    from bot.routers.auth import create_telegram_customer_session

    payload = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 42})}
    init_data = _signed_init_data(payload, "222:retained")
    account = {"preferredRole": "provider", "clientRegistered": True, "providerRegistered": False}
    with (
        patch("bot.routers.auth.upsert_telegram_customer_profile", return_value={"id": "tg-42"}) as upsert,
        patch("bot.routers.auth.build_user_account_status", return_value=account),
        patch("bot.routers.auth.issue_browser_login", return_value={}) as issue,
        patch("bot.routers.auth.set_browser_session"),
        patch("bot.routers.auth.update_customer_profile") as update,
        patch("bot.routers.auth._provider_account_summary") as provider_summary,
    ):
        session = create_telegram_customer_session(Response(), {}, init_data, "provider")
    assert session["preferredRole"] == "customer"
    assert "providerAccount" not in session
    assert issue.call_args.args[:2] == ("customer", "tg-42")
    upsert.assert_called_once_with({"id": 42}, bot_kind=None)
    update.assert_not_called()
    provider_summary.assert_not_called()


def test_shared_bot_copy_is_also_rendered_on_public_pages(shared):
    from fastapi.testclient import TestClient
    from bot.fastapi_app import app, _shared_telegram_public_copy

    assert 'content="1"' in _shared_telegram_public_copy('<meta name="pomich-telegram-single-bot" content="0" />')
    client = TestClient(app)
    for path in ("/about", "/privacy", "/llms.txt", "/evakuator"):
        response = client.get(path)
        assert response.status_code == 200
        assert "pomich_ua_bot" not in response.text


def test_shared_otp_does_not_reuse_legacy_transport_records(shared):
    from bot.otp_verification import _otp_on_current_transport

    assert not _otp_on_current_transport({}, "customer")
    assert not _otp_on_current_transport({"telegramTransportId": "111"}, "customer")
    assert _otp_on_current_transport({"telegramTransportId": "222"}, "customer")


def test_registered_partner_commands_share_transport_but_check_membership(shared):
    update = {"message": {"chat": {"id": 42, "type": "private"}, "from": {"id": 42}, "text": "/online"}}
    client = FakeTelegramClient("provider")
    with (
        patch("bot.telegram_bot.upsert_telegram_customer_profile"),
        patch("bot.telegram_bot.get_customer_profile", return_value={"linkedProviderId": "provider-42"}),
        patch("bot.telegram_bot.is_customer_provider_registered", side_effect=[False, True]),
        patch("bot.telegram_bot.update_provider_presence") as update_presence,
    ):
        assert handle_update(update, client, bot_kind="provider")["type"] == "online-unlinked"
        update_presence.assert_not_called()
        assert handle_update(update, client, bot_kind="provider")["type"] == "online"
        update_presence.assert_called_once_with("provider-42", {"status": "online"})


def test_staging_handle_is_isolated_and_cannot_override_canonical_production(shared, monkeypatch):
    from bot.fastapi_app import _shared_telegram_public_copy

    monkeypatch.setenv("TELEGRAM_PROVIDER_BOT_USERNAME", "isolated_pomich_bot")
    assert get_telegram_bot_configs()[0].username == "pomich_help_bot"
    monkeypatch.setenv("WEB_APP_URL", "https://pomich-staging.example")
    assert get_telegram_bot_configs()[0].username == "isolated_pomich_bot"
    raw = '<meta name="pomich-telegram-single-bot" content="0" /> @pomich_help_bot @pomich_ua_bot'
    rendered = _shared_telegram_public_copy(raw)
    assert 'data-username="isolated_pomich_bot"' in rendered
    assert "@pomich_help_bot" not in rendered and "@pomich_ua_bot" not in rendered
