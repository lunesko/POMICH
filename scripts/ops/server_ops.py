"""Server operations for POMICH: status, deploy, tunnel setup."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import paramiko

from ssh_common import BOT_TOKEN, HOST, REMOTE_DIR, USER, latest_tunnel_url, require_password, run as ssh_run, ssh_connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WEB_APP_URL = os.environ.get("POMICH_WEB_APP_URL", "http://157.173.101.252:8000/")

SKIP_DIRS = {
    "node_modules", ".git", "dist", "__pycache__", ".venv",
    ".mypy_cache", ".pytest_cache", ".vscode", "openroadaid",
}
SKIP_FILES = {".env.deploy", "deploy.py"}

_LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"
# Landing hero + PWA icons break silently if only LFS pointer stubs are uploaded.
_REQUIRED_BINARY_ASSETS = (
    PROJECT_ROOT / "public" / "maps" / "ukraine-basemap.webp",
    PROJECT_ROOT / "public" / "maps" / "ukraine-basemap.jpg",
    PROJECT_ROOT / "public" / "og-cover-v2.png",
    PROJECT_ROOT / "public" / "pomich-logo.png",
    PROJECT_ROOT / "public" / "favicon.png",
    PROJECT_ROOT / "public" / "favicon.ico",
    PROJECT_ROOT / "public" / "favicon-32.png",
    PROJECT_ROOT / "public" / "icon-192.png",
    PROJECT_ROOT / "public" / "icon-512.png",
    PROJECT_ROOT / "public" / "apple-touch-icon.png",
)



def _password_hash(password: str) -> str:
    """Argon2id PHC string for account configs; never write plaintext passwords to .env.

    Docker Compose interpolates $VAR in env files, so every $ is escaped as $$.
    """
    from argon2 import PasswordHasher

    return PasswordHasher().hash(password).replace("$", "$$")


def _remember_bootstrap_passwords(**passwords: str) -> None:
    """Generated passwords are stored only as hashes on the server; keep a local 0600 copy."""
    import json
    from pathlib import Path

    target = Path(__file__).resolve().parents[2 if "scripts" in Path(__file__).parts else 0] / "secrets" / "bootstrap-credentials.local.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(passwords, indent=2), encoding="utf-8")
    target.chmod(0o600)
    print(f"  Bootstrap passwords saved to {target} (gitignored). Rotate after first login.")

def run(ssh: paramiko.SSHClient, cmd: str, *, check: bool = False, timeout: int = 600) -> tuple[str, str, int]:
    print(f"$ {cmd}")
    rc, out, err = ssh_run(ssh, cmd, timeout=timeout)
    if out:
        print(out)
    if err:
        print(f"STDERR: {err}")
    if check and rc != 0:
        raise RuntimeError(f"Command failed ({rc}): {cmd}")
    return out, err, rc


def _is_lfs_pointer(path: Path) -> bool:
    try:
        return path.read_bytes()[:64].startswith(_LFS_POINTER_PREFIX)
    except OSError:
        return False


def ensure_git_lfs_assets() -> None:
    """Materialize Git LFS binaries before SFTP upload (cloud VMs often have pointers only)."""
    print("Ensuring Git LFS assets are pulled (maps/icons)...")
    try:
        subprocess.run(
            ["git", "lfs", "pull"],
            cwd=PROJECT_ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        print(f"WARNING: git lfs pull failed: {exc}")

    missing = [str(path) for path in _REQUIRED_BINARY_ASSETS if not path.is_file()]
    pointers = [str(path) for path in _REQUIRED_BINARY_ASSETS if path.is_file() and _is_lfs_pointer(path)]
    if missing or pointers:
        detail = []
        if missing:
            detail.append(f"missing: {', '.join(missing)}")
        if pointers:
            detail.append(f"still LFS pointers: {', '.join(pointers)}")
        raise RuntimeError(
            "Required binary assets are not ready for deploy ("
            + "; ".join(detail)
            + "). Run `git lfs pull` and retry."
        )
    print("Git LFS assets OK (basemap + icons).")


def upload_project(ssh: paramiko.SSHClient) -> None:
    ensure_git_lfs_assets()
    sftp = ssh.open_sftp()
    local_root = PROJECT_ROOT
    skipped_lfs = 0

    def ensure_remote_dir(remote_path: str) -> None:
        parts = remote_path.strip("/").split("/")
        current = ""
        for part in parts:
            current = f"{current}/{part}" if current else f"/{part}"
            try:
                sftp.stat(current)
            except FileNotFoundError:
                sftp.mkdir(current)

    ensure_remote_dir(REMOTE_DIR)

    for root, dirs, files in os.walk(local_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel = os.path.relpath(root, local_root).replace("\\", "/")
        remote_base = REMOTE_DIR if rel == "." else f"{REMOTE_DIR}/{rel}"
        ensure_remote_dir(remote_base)
        for filename in files:
            if filename in SKIP_FILES:
                continue
            if filename.endswith(".pyc"):
                continue
            local_path = os.path.join(root, filename)
            if _is_lfs_pointer(Path(local_path)):
                skipped_lfs += 1
                continue
            remote_path = f"{remote_base}/{filename}"
            sftp.put(local_path, remote_path)

    sftp.close()
    if skipped_lfs:
        print(f"Skipped {skipped_lfs} Git LFS pointer stub(s) during upload")
    print(f"Uploaded project to {REMOTE_DIR}")


def read_existing_env_value(ssh: paramiko.SSHClient, key: str) -> str | None:
    out, _, rc = run(
        ssh,
        f"grep '^{key}=' {REMOTE_DIR}/.env.production 2>/dev/null | head -1 | cut -d= -f2-",
        check=False,
    )
    value = out.strip() if rc == 0 and out.strip() else ""
    return value or None


def read_existing_encryption_key(ssh: paramiko.SSHClient) -> str | None:
    return read_existing_env_value(ssh, "POMICH_ENCRYPTION_KEY")


def _bootstrap_secret(nbytes: int = 32) -> str:
    import secrets

    return secrets.token_urlsafe(nbytes)


def write_env_production(
    ssh: paramiko.SSHClient,
    *,
    web_app_url: str | None = None,
    telegram_mode: str = "polling",
    encryption_key: str | None = None,
    force: bool = False,
) -> str:
    """Create `.env.production` only when missing.

    Never clobber a live file: rewriting secrets breaks the Postgres volume
    password and wipes Telegram bot tokens. Pass force=True only for
    intentional bootstrap on a fresh host.
    """
    existing_key = read_existing_encryption_key(ssh)
    if existing_key and not force:
        print("Keeping existing .env.production (use force=True to rewrite)")
        return existing_key

    app_url = web_app_url or WEB_APP_URL
    cors_origin = app_url.rstrip("/")
    if not encryption_key:
        encryption_key = existing_key
    if not encryption_key:
        try:
            from cryptography.fernet import Fernet

            encryption_key = Fernet.generate_key().decode("ascii")
        except Exception:
            encryption_key = _bootstrap_secret(32)

    def _secret(env_name: str, nbytes: int = 32) -> str:
        from_env = (os.environ.get(env_name) or "").strip()
        if from_env:
            return from_env
        existing = read_existing_env_value(ssh, env_name)
        if existing and "2026" not in existing and "replace" not in existing.lower():
            return existing
        return _bootstrap_secret(nbytes)

    admin_token = _secret("POMICH_ADMIN_TOKEN")
    provider_token = _secret("POMICH_PROVIDER_TOKEN")
    admin_session_secret = _secret("POMICH_ADMIN_SESSION_SECRET")
    provider_session_secret = _secret("POMICH_PROVIDER_SESSION_SECRET")
    session_secret = _secret("POMICH_CUSTOMER_SESSION_SECRET")
    # Always prefer an already-configured DB password so a Postgres volume
    # initialized earlier keeps accepting connections.
    db_password = (
        (os.environ.get("POSTGRES_PASSWORD") or "").strip()
        or read_existing_env_value(ssh, "POSTGRES_PASSWORD")
        or _bootstrap_secret(24)
    )
    admin_password = (os.environ.get("POMICH_BOOTSTRAP_ADMIN_PASSWORD") or "").strip() or _bootstrap_secret(18)
    provider_password = (os.environ.get("POMICH_BOOTSTRAP_PROVIDER_PASSWORD") or "").strip() or _bootstrap_secret(18)
    if not os.environ.get("POMICH_BOOTSTRAP_ADMIN_PASSWORD") or not os.environ.get("POMICH_BOOTSTRAP_PROVIDER_PASSWORD"):
        _remember_bootstrap_passwords(dispatcher=admin_password, oleksandr=provider_password)

    if not BOT_TOKEN:
        print("WARNING: TELEGRAM_BOT_TOKEN not set; bot will not start until configured on server")
    env_content = f"""VITE_APP_NAME=POMICH
VITE_APP_ENV=production
VITE_APP_VERSION=0.1.0
POMICH_RUNTIME=production
POMICH_ALLOW_HTTP_PILOT=true
POMICH_CORS_ORIGINS={cors_origin}
POMICH_ADMIN_TOKEN={admin_token}
POMICH_PROVIDER_TOKEN={provider_token}
POMICH_ADMIN_SESSION_SECRET={admin_session_secret}
POMICH_PROVIDER_SESSION_SECRET={provider_session_secret}
POMICH_CUSTOMER_SESSION_SECRET={session_secret}
POMICH_ADMIN_ACCOUNTS=[{{"username":"dispatcher","passwordHash":"{_password_hash(admin_password)}"}}]
POMICH_PROVIDER_ACCOUNTS=[{{"providerId":"provider-oleksandr","username":"oleksandr","passwordHash":"{_password_hash(provider_password)}"}}]
TELEGRAM_BOT_TOKEN={BOT_TOKEN}
TELEGRAM_MODE={telegram_mode}
WEB_APP_URL={app_url if app_url.endswith('/') else app_url + '/'}
POMICH_ENCRYPTION_KEY={encryption_key}
POMICH_STORAGE_BACKEND=sql
POSTGRES_DB=pomich
POSTGRES_USER=pomich
POSTGRES_PASSWORD={db_password}
DATABASE_URL=postgresql://pomich:{db_password}@postgres:5432/pomich
"""
    run(ssh, f"cat > {REMOTE_DIR}/.env.production << 'ENVEOF'\n{env_content}\nENVEOF")
    print("Wrote .env.production (secrets generated or preserved; values not logged)")
    return encryption_key


def setup_cloudflare_tunnel(ssh: paramiko.SSHClient) -> str:
    run(ssh, "command -v cloudflared >/dev/null 2>&1 || (curl -fsSL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared)")
    service = """[Unit]
Description=Cloudflare Tunnel for POMICH
After=network.target docker.service

[Service]
Type=simple
ExecStart=/usr/local/bin/cloudflared tunnel --url http://127.0.0.1:8000 --logfile /var/log/pomich-tunnel.log --loglevel info
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
"""
    run(ssh, f"cat > /etc/systemd/system/pomich-tunnel.service << 'EOF'\n{service}\nEOF")
    run(ssh, "systemctl daemon-reload")
    run(ssh, "systemctl enable pomich-tunnel")
    run(ssh, "systemctl restart pomich-tunnel")
    print("Waiting 15s for tunnel URL...")
    time.sleep(15)
    tunnel_url = latest_tunnel_url(ssh)
    if not tunnel_url:
        raise RuntimeError("Could not detect Cloudflare tunnel URL from logs")
    print(f"Tunnel URL: {tunnel_url}")
    return tunnel_url


def set_telegram_webhook(ssh: paramiko.SSHClient, tunnel_url: str) -> None:
    if not BOT_TOKEN:
        return
    webhook_url = f"{tunnel_url.rstrip('/')}/api/telegram/webhook"
    run(ssh, f"curl -sf 'https://api.telegram.org/bot{BOT_TOKEN}/setWebhook?url={webhook_url}'")


def main() -> int:
    sys.stdout.reconfigure(errors="replace")
    require_password()
    action = sys.argv[1] if len(sys.argv) > 1 else "status"

    ssh = ssh_connect()
    try:
        if action == "status":
            for cmd in [
                "docker ps --filter name=pomich --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'",
                "curl -sf http://127.0.0.1:8000/api/health || echo HEALTH_FAILED",
                f"grep -E '^(WEB_APP_URL|TELEGRAM_MODE|TELEGRAM_BOT_TOKEN|POMICH_CORS)' {REMOTE_DIR}/.env.production 2>/dev/null || echo NO_ENV",
                f"docker compose -f {REMOTE_DIR}/docker-compose.production.yml --env-file {REMOTE_DIR}/.env.production logs --tail=15 pomich-app 2>/dev/null || true",
            ]:
                print(f"\n=== {cmd} ===")
                run(ssh, cmd)
            return 0

        if action == "deploy":
            # Prefer the stable public origin when nginx already fronts the app.
            public_url = (
                (os.environ.get("POMICH_WEB_APP_URL") or "").strip()
                or read_existing_env_value(ssh, "WEB_APP_URL")
                or latest_tunnel_url(ssh)
                or "https://pomich.help/"
            )
            if not public_url.endswith("/"):
                public_url += "/"
            print(f"Using public URL: {public_url}")
            upload_project(ssh)
            # Preserve live secrets / Telegram tokens / DB password.
            write_env_production(ssh, web_app_url=public_url, telegram_mode="webhook", force=False)
            run(ssh, f"chmod +x {REMOTE_DIR}/start.sh")
            # Rebuild app without wiping the Postgres volume or env.
            run(
                ssh,
                f"cd {REMOTE_DIR} && chown -R 10001:10001 data && docker compose -f docker-compose.production.yml --env-file .env.production up -d postgres && docker compose -f docker-compose.production.yml --env-file .env.production build pomich-app && docker compose -f docker-compose.production.yml --env-file .env.production run --rm --no-deps pomich-app python3 -m bot.migrate && docker compose -f docker-compose.production.yml --env-file .env.production up -d pomich-app",
                check=True,
            )
            print("Waiting 45s for startup...")
            time.sleep(45)
            set_telegram_webhook(ssh, public_url.rstrip("/"))
            run(ssh, "curl -sf http://127.0.0.1:8000/api/health || echo HEALTH_FAILED")
            run(ssh, f"curl -sk {public_url.rstrip('/')}/api/health || echo PUBLIC_HEALTH_FAILED")
            # Keep nginx security headers / upstream keepalive in sync with deploy.py.
            try:
                from pathlib import Path as _Path

                repo_root = _Path(__file__).resolve().parents[2]
                if str(repo_root) not in sys.path:
                    sys.path.insert(0, str(repo_root))
                import deploy as deploy_mod

                deploy_mod.publish_web_dist(ssh)
                deploy_mod.setup_nginx(ssh)
            except Exception as exc:  # noqa: BLE001 — deploy helpers are best-effort on ops path
                print(f"[WARN] nginx refresh skipped: {exc}")
            print(f"\nDeploy complete. HTTPS URL: {public_url}")
            return 0

        if action == "tunnel":
            tunnel_url = setup_cloudflare_tunnel(ssh)
            write_env_production(ssh, web_app_url=f"{tunnel_url}/", telegram_mode="webhook")
            run(ssh, f"cd {REMOTE_DIR} && chown -R 10001:10001 data && docker compose -f docker-compose.production.yml --env-file .env.production build pomich-app && docker compose -f docker-compose.production.yml --env-file .env.production run --rm --no-deps pomich-app python3 -m bot.migrate && docker compose -f docker-compose.production.yml --env-file .env.production up -d pomich-app", check=True)
            time.sleep(30)
            set_telegram_webhook(ssh, tunnel_url)
            print(f"\nHTTPS URL for BotFather: {tunnel_url}/")
            return 0

        print(f"Unknown action: {action}. Use: status | deploy | tunnel")
        return 2
    finally:
        ssh.close()


if __name__ == "__main__":
    raise SystemExit(main())
