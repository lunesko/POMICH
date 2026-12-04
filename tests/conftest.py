import pytest

from tests.helpers import use_temp_store


@pytest.fixture(autouse=True)
def _telegram_queue_inline_by_default(monkeypatch):
    """Keep Telegram notify assertions deterministic in unit tests."""
    monkeypatch.setenv("POMICH_TELEGRAM_QUEUE_INLINE", "1")
    monkeypatch.setenv("POMICH_EXPIRE_MIN_INTERVAL_SECONDS", "0")
    # Module reads the interval at import time — override the live value too.
    monkeypatch.setattr("bot.order_store._EXPIRE_STALE_MIN_INTERVAL_SECONDS", 0.0)
    # Prevent repo-root `.env` from undoing monkeypatched Telegram env vars.
    monkeypatch.setenv("POMICH_SKIP_LOCAL_ENV", "1")


@pytest.fixture
def temp_store(monkeypatch, tmp_path):
    return use_temp_store(monkeypatch, tmp_path)


@pytest.fixture(autouse=True)
def isolated_auth_registry(monkeypatch, tmp_path):
    monkeypatch.setenv("POMICH_AUTH_DB_PATH", str(tmp_path / "auth.sqlite3"))


@pytest.fixture(autouse=True)
def _reset_local_rate_limits():
    """Per-process fixed-window counters (OTP per phone/day) must not leak between tests."""
    from bot import rate_limits

    rate_limits._LOCAL.clear()
    yield
    rate_limits._LOCAL.clear()
