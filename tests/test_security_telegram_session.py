"""SEC-005: chat session data only for the signed Telegram user of that chat."""

from __future__ import annotations

import hashlib
import hmac
import time
import urllib.parse

from fastapi.testclient import TestClient

from bot.fastapi_app import app
from tests.helpers import use_temp_store

TOKEN = "123456:telegram-token"


def _signed(payload: dict[str, str]) -> str:
    check = "\n".join(f"{key}={value}" for key, value in sorted(payload.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    return urllib.parse.urlencode({**payload, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


def test_signed_init_data_without_user_cannot_read_a_chat_session(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    client = TestClient(app)
    init_data = _signed({"auth_date": str(int(time.time())), "query_id": "q"})
    response = client.get("/api/telegram/session/777", headers={"X-Telegram-Init-Data": init_data})
    assert response.status_code == 401


def test_production_without_bots_refuses_chat_sessions(monkeypatch, tmp_path) -> None:
    use_temp_store(monkeypatch, tmp_path)
    for name in ("TELEGRAM_BOT_TOKEN", "VITE_TELEGRAM_BOT_TOKEN", "TELEGRAM_CUSTOMER_BOT_TOKEN", "TELEGRAM_PROVIDER_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("POMICH_RUNTIME", "production")
    monkeypatch.setattr("bot.api_deps.validate_runtime_config", lambda: None, raising=False)
    client = TestClient(app)
    assert client.get("/api/telegram/session/777").status_code == 403
