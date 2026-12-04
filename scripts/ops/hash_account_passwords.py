"""Convert plaintext account passwords in an env file to Argon2id hashes (SEC-008).

Usage (on the server, after a backup of the env file):
    python3 scripts/ops/hash_account_passwords.py /opt/pomich/.env.production          # dry run
    python3 scripts/ops/hash_account_passwords.py /opt/pomich/.env.production --apply

Plaintext "password" fields become "passwordHash" (Argon2id, $ escaped as $$ for Docker
Compose). Legacy "sha256:" hashes cannot be upgraded without the password: they are listed
so those accounts can get a new password. Nothing secret is printed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ACCOUNT_KEYS = ("POMICH_ADMIN_ACCOUNTS", "POMICH_PROVIDER_ACCOUNTS")


def _accounts(raw: str) -> list[dict]:
    value = json.loads(raw.replace("$$", "$"))
    if isinstance(value, dict):
        accounts = []
        for key, item in value.items():
            account = dict(item) if isinstance(item, dict) else {"password": str(item)}
            account.setdefault("username", key)
            account.setdefault("providerId", key)
            accounts.append(account)
        return accounts
    return [item for item in value if isinstance(item, dict)]


def upgrade(env_text: str) -> tuple[str, list[str]]:
    from argon2 import PasswordHasher

    hasher = PasswordHasher()
    notes: list[str] = []
    lines = env_text.splitlines()
    for index, line in enumerate(lines):
        key, sep, raw = line.partition("=")
        if not sep or key.strip() not in ACCOUNT_KEYS or not raw.strip():
            continue
        accounts = _accounts(raw.strip())
        for account in accounts:
            label = str(account.get("username") or account.get("providerId") or account.get("id") or "?")
            if account.get("password"):
                account["passwordHash"] = hasher.hash(str(account.pop("password")))
                notes.append(f"{key.strip()}: {label} plaintext -> argon2id")
            elif str(account.get("passwordHash") or "").startswith("sha256:"):
                notes.append(f"{key.strip()}: {label} has a legacy sha256 hash; set a new password")
        lines[index] = f"{key}=" + json.dumps(accounts, ensure_ascii=False, separators=(",", ":")).replace("$", "$$")
    return "\n".join(lines) + ("\n" if env_text.endswith("\n") else ""), notes


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    path = Path(argv[0])
    updated, notes = upgrade(path.read_text(encoding="utf-8"))
    for note in notes or ["nothing to change"]:
        print(note)
    if "--apply" in argv and notes:
        path.write_text(updated, encoding="utf-8")
        print(f"updated {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
