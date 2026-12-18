#!/usr/bin/env python3
"""Configure Telegram webhooks + menu buttons for both POMICH bots.

Does not print tokens. Requires env (or .env):

  TELEGRAM_CUSTOMER_BOT_TOKEN
  TELEGRAM_PROVIDER_BOT_TOKEN
  WEB_APP_URL=https://pomich.help   # or per-bot WEB_APP URLs

Usage:
  python scripts/ops/telegram_set_webhooks.py
  python scripts/ops/telegram_set_webhooks.py --origin https://pomich.help

BotFather (manual, once per bot):
  1. Set name / description / short description
  2. Set commands (customer vs provider lists in docs/TELEGRAM_TWO_BOTS.md)
  3. Domain: pomich.help
  4. This script sets menu button + webhook
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.telegram_config import (  # noqa: E402
    get_base_web_app_url,
    get_telegram_bot_config,
    get_telegram_web_app_url,
    load_local_env,
    single_telegram_bot_enabled,
    SINGLE_BOT_USERNAME,
    telegram_webhook_url,
)
from bot.telegram_bot import (  # noqa: E402
    CUSTOMER_MENU_TEXT,
    PROVIDER_MENU_TEXT,
    TelegramApiError,
    TelegramBotClient,
)

CUSTOMER_COMMANDS = [
    {"command": "start", "description": "Старт клієнта"},
    {"command": "app", "description": "Відкрити POMICH"},
    {"command": "order", "description": "Створити заявку"},
    {"command": "status", "description": "Статус заявки"},
    {"command": "profile", "description": "Профіль клієнта"},
    {"command": "history", "description": "Історія заявок"},
    {"command": "cancel", "description": "Скасувати заявку"},
    {"command": "support", "description": "Підтримка"},
    {"command": "help", "description": "Довідка"},
]

PROVIDER_COMMANDS = [
    {"command": "start", "description": "Старт партнера"},
    {"command": "app", "description": "Кабінет партнера"},
    {"command": "dashboard", "description": "Дашборд"},
    {"command": "online", "description": "Вийти на лінію"},
    {"command": "offline", "description": "Зійти з лінії"},
    {"command": "offers", "description": "Активні офери"},
    {"command": "orders", "description": "Мої заявки"},
    {"command": "profile", "description": "Профіль партнера"},
    {"command": "verify", "description": "Верифікація"},
    {"command": "support", "description": "Підтримка"},
    {"command": "help", "description": "Довідка"},
]


def configure_bot(kind: str, origin: str | None) -> int:
    config = get_telegram_bot_config(kind)  # type: ignore[arg-type]
    if config is None:
        if single_telegram_bot_enabled():
            print("FAIL: retained Telegram bot token is required")
            return 1
        print(f"SKIP {kind}: token not configured")
        return 0

    webhook = telegram_webhook_url(kind, origin=origin)  # type: ignore[arg-type]
    web_app = get_telegram_web_app_url(kind)  # type: ignore[arg-type]
    shared = single_telegram_bot_enabled()
    if shared:
        # Open the app without an explicit provider role from the common menu.
        web_app = origin or get_base_web_app_url()
    if origin and not web_app:
        role = kind
        web_app = f"{origin.rstrip('/')}/?role={role}&tgBot={role}"
    if not webhook or not web_app:
        print(f"FAIL {kind}: missing WEB_APP_URL / origin for webhook + menu")
        return 1

    client = TelegramBotClient(kind=kind)  # type: ignore[arg-type]
    me = client.get_me()
    if shared and str(me.get("username") or "").lower() != SINGLE_BOT_USERNAME:
        print(f"FAIL: retained token does not belong to @{SINGLE_BOT_USERNAME}")
        return 1
    username = me.get("username") or config.username
    menu_text = CUSTOMER_MENU_TEXT if kind == "customer" else PROVIDER_MENU_TEXT
    commands = CUSTOMER_COMMANDS if kind == "customer" else PROVIDER_COMMANDS
    if shared:
        menu_text = "Відкрити POMICH"
        commands = [
            {"command": "start", "description": "Вибрати роль"},
            {"command": "app", "description": "Відкрити POMICH"},
            {"command": "phone", "description": "Підтвердити свій номер"},
            *[item for item in CUSTOMER_COMMANDS if item["command"] in {"order", "status", "history", "cancel"}],
            *[item for item in PROVIDER_COMMANDS if item["command"] in {"dashboard", "online", "offline", "offers", "orders"}],
        ]

    print(f"Configuring {kind} bot @{username}")
    print(f"  webhook: {webhook}")
    print(f"  menu: {menu_text} -> {web_app}")

    import os

    secret = (
        (os.getenv(f"TELEGRAM_{kind.upper()}_WEBHOOK_SECRET") or "").strip()
        or (os.getenv("TELEGRAM_WEBHOOK_SECRET") or "").strip()
    )
    if shared and not secret:
        print("FAIL: shared webhook secret is required")
        return 1
    webhook_payload: dict = {"url": webhook, "allowed_updates": ["message", "callback_query"]}
    if secret:
        webhook_payload["secret_token"] = secret
        print("  secret_token: configured")
    else:
        print("  secret_token: MISSING (set TELEGRAM_WEBHOOK_SECRET)")

    try:
        client.request("setWebhook", webhook_payload)
        client.set_chat_menu_button(menu_text, web_app)
        client.set_my_commands(commands)
    except TelegramApiError as exc:
        print(f"FAIL {kind}: {exc}")
        return 1

    info = client.get_webhook_info()
    print(f"  ok webhook_url={info.get('url') or '<empty>'}")
    return 0


def main() -> int:
    load_local_env()
    parser = argparse.ArgumentParser(description="Set POMICH Telegram webhooks and menu buttons")
    parser.add_argument("--origin", default=None, help="Public HTTPS origin, e.g. https://pomich.help")
    args = parser.parse_args()
    origin = (args.origin or get_base_web_app_url() or "").rstrip("/") or None
    if not origin:
        print("Set WEB_APP_URL or pass --origin https://pomich.help")
        return 2

    code = 0
    for kind in (("provider",) if single_telegram_bot_enabled() else ("customer", "provider")):
        code = max(code, configure_bot(kind, origin))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
