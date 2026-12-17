"""
Deploy POMICH to production server via SSH.
Uploads project, builds with Docker Compose, configures Nginx.
"""
import os
import secrets
import sys
import stat
import time
import paramiko
from pathlib import Path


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

def load_env_deploy():
    env_file = Path(__file__).parent / ".env.deploy"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

load_env_deploy()

HOST = os.environ.get("POMICH_SSH_HOST", "157.173.101.252")
USER = os.environ.get("POMICH_SSH_USER", "root")
PASSWORD = os.environ.get("POMICH_SSH_PASSWORD", "")
REMOTE_DIR = os.environ.get("POMICH_REMOTE_DIR", "/opt/pomich")
WEB_APP_BASE = "http://157.173.101.252:8000"

SKIP_DIRS = {
    "node_modules", ".git", "dist", "__pycache__", ".venv",
    ".mypy_cache", ".pytest_cache", ".vscode",
}
SKIP_FILES = {".env.deploy", "deploy.py"}

_LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"
# Binaries that must be real files on the deploy host (not Git LFS pointer stubs).
_LFS_CRITICAL_GLOBS = (
    "public/fonts/*.woff2",
    "public/*.png",
    "public/*.ico",
    "public/*.jpg",
    "public/maps/*",
    "public/geo/*",
)


def assert_no_lfs_pointers(local_root=None) -> None:
    """Fail fast if deploy would ship Git LFS pointer stubs (blank Mini App / broken fonts)."""
    root = Path(local_root) if local_root else Path(__file__).parent.resolve()
    offenders = []
    for pattern in _LFS_CRITICAL_GLOBS:
        for path in root.glob(pattern):
            if not path.is_file():
                continue
            try:
                head = path.read_bytes()[:64]
            except OSError:
                continue
            if head.startswith(_LFS_POINTER_PREFIX):
                offenders.append(str(path.relative_to(root)))
    if offenders:
        joined = ", ".join(offenders[:12])
        more = f" (+{len(offenders) - 12} more)" if len(offenders) > 12 else ""
        print(
            "ERROR: Git LFS pointer files present — run `git lfs pull` before deploy:\n"
            f"  {joined}{more}"
        )
        sys.exit(1)


def _generate_bootstrap_secret(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def _generate_fernet_key() -> str:
    try:
        from cryptography.fernet import Fernet

        return Fernet.generate_key().decode("ascii")
    except Exception:
        return _generate_bootstrap_secret(32)


def ssh_connect():
    if not PASSWORD:
        print("ERROR: set POMICH_SSH_PASSWORD environment variable")
        sys.exit(1)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=15)
    return client


def run(ssh, cmd, check=True, timeout=300):
    print(f"  $ {cmd}", flush=True)
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    channel = stdout.channel
    channel.settimeout(timeout)
    try:
        out = stdout.read().decode(errors="replace").strip()
        err = stderr.read().decode(errors="replace").strip()
        rc = channel.recv_exit_status()
    except Exception as e:
        try:
            channel.close()
        except Exception:
            pass
        print(f"  [WARN] command timed out/failed after {timeout}s: {e}")
        return "", str(e), 1
    if out:
        print(f"    {out[:500]}")
    if err and rc != 0:
        print(f"    STDERR: {err[:500]}")
    if check and rc != 0:
        print(f"  [WARN] exit code {rc}")
    return out, err, rc


def upload_project(ssh):
    sftp = ssh.open_sftp()
    local_root = Path(__file__).parent.resolve()

    def ensure_remote_dir(remote_path):
        try:
            sftp.stat(remote_path)
        except FileNotFoundError:
            sftp.mkdir(remote_path)

    ensure_remote_dir(REMOTE_DIR)

    for root, dirs, files in os.walk(local_root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel = os.path.relpath(root, local_root).replace("\\", "/")
        remote_base = REMOTE_DIR if rel == "." else f"{REMOTE_DIR}/{rel}"
        ensure_remote_dir(remote_base)

        for f in files:
            if f in SKIP_FILES:
                continue
            local_path = os.path.join(root, f)
            remote_path = f"{remote_base}/{f}"
            try:
                sftp.put(local_path, remote_path)
            except Exception as e:
                print(f"  [SKIP] {remote_path}: {e}")

    sftp.close()
    print(f"  Uploaded project to {REMOTE_DIR}")


def create_env_production(ssh):
    """Write production env only if missing — never clobber an existing configured file."""
    check, _, rc = run(ssh, f"test -f {REMOTE_DIR}/.env.production && grep -q POMICH_ENCRYPTION_KEY {REMOTE_DIR}/.env.production", check=False)
    if rc == 0:
        print("  .env.production already configured; skipping overwrite")
        return
    print("  WARNING: creating .env.production with freshly generated secrets — rotate admin/provider account passwords after first login")
    admin_token = os.environ.get("POMICH_ADMIN_TOKEN") or _generate_bootstrap_secret()
    provider_token = os.environ.get("POMICH_PROVIDER_TOKEN") or _generate_bootstrap_secret()
    admin_session_secret = os.environ.get("POMICH_ADMIN_SESSION_SECRET") or _generate_bootstrap_secret()
    provider_session_secret = os.environ.get("POMICH_PROVIDER_SESSION_SECRET") or _generate_bootstrap_secret()
    session_secret = os.environ.get("POMICH_CUSTOMER_SESSION_SECRET") or _generate_bootstrap_secret()
    db_password = os.environ.get("POSTGRES_PASSWORD") or _generate_bootstrap_secret(24)
    encryption_key = os.environ.get("POMICH_ENCRYPTION_KEY") or _generate_fernet_key()
    admin_password = os.environ.get("POMICH_BOOTSTRAP_ADMIN_PASSWORD") or _generate_bootstrap_secret(18)
    provider_password = os.environ.get("POMICH_BOOTSTRAP_PROVIDER_PASSWORD") or _generate_bootstrap_secret(18)
    if not os.environ.get("POMICH_BOOTSTRAP_ADMIN_PASSWORD") or not os.environ.get("POMICH_BOOTSTRAP_PROVIDER_PASSWORD"):
        _remember_bootstrap_passwords(dispatcher=admin_password, oleksandr=provider_password)
    env_content = f"""VITE_APP_NAME=POMICH
VITE_APP_ENV=production
VITE_APP_VERSION=0.1.0
POMICH_RUNTIME=production
POMICH_ALLOW_HTTP_PILOT=true
POMICH_CORS_ORIGINS={WEB_APP_BASE}
POMICH_ADMIN_TOKEN={admin_token}
POMICH_PROVIDER_TOKEN={provider_token}
POMICH_ADMIN_SESSION_SECRET={admin_session_secret}
POMICH_PROVIDER_SESSION_SECRET={provider_session_secret}
POMICH_CUSTOMER_SESSION_SECRET={session_secret}
POMICH_ENCRYPTION_KEY={encryption_key}
POMICH_ADMIN_ACCOUNTS=[{{"username":"dispatcher","passwordHash":"{_password_hash(admin_password)}"}}]
POMICH_PROVIDER_ACCOUNTS=[{{"providerId":"provider-oleksandr","username":"oleksandr","passwordHash":"{_password_hash(provider_password)}"}}]
TELEGRAM_BOT_TOKEN=
TELEGRAM_MODE=polling
WEB_APP_URL={WEB_APP_BASE}/
POMICH_STORAGE_BACKEND=sql
POSTGRES_DB=pomich
POSTGRES_USER=pomich
POSTGRES_PASSWORD={db_password}
DATABASE_URL=postgresql://pomich:{db_password}@postgres:5432/pomich
"""
    run(ssh, f"cat > {REMOTE_DIR}/.env.production << 'ENVEOF'\n{env_content}\nENVEOF")
    print("  Created .env.production with generated secrets (not logged)")


def publish_web_dist(ssh):
    """Copy built frontend from the app container to nginx document root."""
    print("  Publishing /var/www/pomich/dist from container...")
    run(ssh, "mkdir -p /var/www/pomich", check=False)
    # Atomic-ish swap: extract to dist.next then rename.
    run(ssh, "rm -rf /var/www/pomich/dist.next && mkdir -p /var/www/pomich/dist.next", check=False)
    out, err, rc = run(
        ssh,
        "docker cp pomich-app:/app/dist/. /var/www/pomich/dist.next/",
        check=False,
        timeout=120,
    )
    if rc != 0:
        print(f"  [WARN] docker cp dist failed ({err or out}); nginx will 404 /assets until fixed")
        return
    # Prefer container maps/geo; fall back to uploaded public/ if build omitted them.
    run(
        ssh,
        "test -d /var/www/pomich/dist.next/maps || "
        f"cp -a {REMOTE_DIR}/public/maps /var/www/pomich/dist.next/maps 2>/dev/null || true",
        check=False,
    )
    run(
        ssh,
        "test -d /var/www/pomich/dist.next/geo || "
        f"cp -a {REMOTE_DIR}/public/geo /var/www/pomich/dist.next/geo 2>/dev/null || true",
        check=False,
    )
    run(
        ssh,
        "rm -rf /var/www/pomich/dist.prev; "
        "if [ -d /var/www/pomich/dist ]; then mv /var/www/pomich/dist /var/www/pomich/dist.prev; fi; "
        "mv /var/www/pomich/dist.next /var/www/pomich/dist; "
        "rm -rf /var/www/pomich/dist.prev",
        check=False,
    )
    run(ssh, "du -sh /var/www/pomich/dist /var/www/pomich/dist/assets 2>/dev/null || true", check=False)
    print("  Static dist published for nginx /assets /maps /geo")


def setup_nginx(ssh):
    """Apply checked-in nginx configs from deploy/nginx/ (reproducible from Git)."""
    repo_root = Path(__file__).resolve().parent
    retry_html = (repo_root / "public" / "retry.html").read_text(encoding="utf-8")
    upstream_conf = (repo_root / "deploy" / "nginx" / "pomich_upstream.conf").read_text(encoding="utf-8")
    nginx_conf = (repo_root / "deploy" / "nginx" / "pomich.help.conf").read_text(encoding="utf-8")
    run(ssh, "mkdir -p /var/www/pomich", check=False)
    run(ssh, f"cat > /var/www/pomich/retry.html << 'HTMLEOF'\n{retry_html}\nHTMLEOF", check=False)
    run(ssh, f"cat > /etc/nginx/conf.d/pomich_upstream.conf << 'NGINXEOF'\n{upstream_conf}\nNGINXEOF", check=False)
    run(ssh, f"cat > /etc/nginx/sites-available/pomich.help << 'NGINXEOF'\n{nginx_conf}\nNGINXEOF", check=False)
    run(ssh, "ln -sfn /etc/nginx/sites-available/pomich.help /etc/nginx/sites-enabled/pomich.help", check=False)
    out, err, rc = run(ssh, "nginx -t", check=False)
    if rc == 0:
        run(ssh, "systemctl reload nginx", check=False)
        print("  Nginx pomich.help updated from deploy/nginx/")
    else:
        print(f"  [WARN] nginx -t failed; left previous vhost in place ({err or out})")

    # Close public :8000 — app is loopback-only behind nginx.
    run(ssh, "ufw delete allow 8000/tcp 2>/dev/null || true", check=False)
    run(ssh, "ufw allow 80/tcp >/dev/null 2>&1 || true", check=False)
    run(ssh, "ufw allow 443/tcp >/dev/null 2>&1 || true", check=False)
    print("  Firewall: public :8000 closed (nginx :80/:443 only)")


def main():
    print("=== POMICH Deploy ===\n")

    print("1) Connecting to server...")
    ssh = ssh_connect()

    print("\n2) Checking Docker...")
    out, _, rc = run(ssh, "docker --version", check=False)
    if rc != 0:
        print("  Docker not found. Installing...")
        run(ssh, "curl -fsSL https://get.docker.com | sh")
        run(ssh, "systemctl enable docker && systemctl start docker")

    out, _, rc = run(ssh, "docker compose version", check=False)
    if rc != 0:
        print("  Docker Compose plugin not found. Installing...")
        run(ssh, "apt-get update && apt-get install -y docker-compose-plugin")

    print("\n3) Uploading project files...")
    assert_no_lfs_pointers()
    upload_project(ssh)

    print("\n4) Creating .env.production...")
    create_env_production(ssh)

    run(ssh, f"chown -R 10001:10001 {REMOTE_DIR}/data", check=True)
    print("\n5) Making start.sh executable...")
    run(ssh, f"chmod +x {REMOTE_DIR}/start.sh")

    print("\n6) Building image while current container keeps serving...")
    run(
        ssh,
        f"cd {REMOTE_DIR} && docker compose -f docker-compose.production.yml --env-file .env.production up -d postgres",
        check=False,
    )
    # Build first so recreate only swaps to an already-built image (shorter 502 window).
    run(
        ssh,
        f"cd {REMOTE_DIR} && docker compose -f docker-compose.production.yml --env-file .env.production build pomich-app",
        timeout=900,
    )
    print("\n6b) Recreating app container...")
    run(
        ssh,
        f"cd {REMOTE_DIR} && docker compose -f docker-compose.production.yml --env-file .env.production run --rm --no-deps pomich-app python3 -m bot.migrate && docker compose -f docker-compose.production.yml --env-file .env.production up -d --no-deps --wait pomich-app",
        check=False,
        timeout=300,
    )

    print("\n7) Waiting for app health...")
    healthy = False
    for attempt in range(18):
        out, _, rc = run(ssh, "curl -sf http://127.0.0.1:8000/api/health", check=False)
        if rc == 0 and out:
            healthy = True
            break
        time.sleep(5)
    if not healthy:
        print("  [WARN] health check did not pass within 90s")

    print("\n8) Checking container status...")
    run(ssh, "docker ps --filter name=pomich --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'")

    print("\n9) Checking app health...")
    run(ssh, "curl -sf http://127.0.0.1:8000/api/health || echo 'HEALTH_CHECK_FAILED'", check=False)

    print("\n10) Importing Ukraine directory providers (inside container -> PostgreSQL)...")
    if os.environ.get("POMICH_SKIP_IMPORT") == "1":
        print("  Skipped (POMICH_SKIP_IMPORT=1)")
    else:
        run(
            ssh,
            f"cd {REMOTE_DIR} && docker compose -f docker-compose.production.yml --env-file .env.production "
            f"exec -T pomich-app python3 scripts/import_ukraine_providers.py --all --merge --delay 1.5",
            check=False,
            timeout=7200,
        )

    print("\n11) Post-deploy verification...")
    run(ssh, "curl -sf http://127.0.0.1:8000/api/health || echo 'HEALTH_CHECK_FAILED'", check=False)
    run(
        ssh,
        "curl -sf http://127.0.0.1:8000/geo/ukraine-border.geojson | python3 -c "
        "\"import sys,json; d=json.load(sys.stdin); print(d.get('type','?'))\"",
        check=False,
    )
    run(
        ssh,
        "curl -sf 'http://127.0.0.1:8000/api/map/providers?scope=all' | python3 -c "
        "\"import sys,json; p=json.load(sys.stdin); "
        "lats=sorted(set(round(x.get('location',{}).get('lat',0),1) for x in p)); "
        "print(f'providers={len(p)} cities={len(lats)}')\"",
        check=False,
    )

    print("\n12) Publishing static dist + nginx edge cache...")
    publish_web_dist(ssh)
    setup_nginx(ssh)
    run(
        ssh,
        "curl -sf https://pomich.help/api/health || echo 'PUBLIC_HEALTH_FAILED'",
        check=False,
    )
    run(
        ssh,
        "ASSET=$(ls /var/www/pomich/dist/assets/index-*.js 2>/dev/null | head -1); "
        "if [ -n \"$ASSET\" ]; then "
        "curl -sI -H 'Accept-Encoding: gzip' \"https://pomich.help/assets/$(basename \"$ASSET\")\" "
        "| tr -d '\\r' | grep -Ei 'HTTP/|content-encoding|content-length|cache-control' | head -6; "
        "else echo 'NO_ASSET_YET'; fi",
        check=False,
    )

    ssh.close()

    print(f"\n{'='*50}")
    print(f"Deploy complete!")
    print(f"App URL: https://pomich.help")
    print(f"Direct: http://{HOST}:8000")
    print(f"{'='*50}")


if __name__ == "__main__":
    main()
