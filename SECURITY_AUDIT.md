# Security release — bug bounty 2026-12

Status of the eight bug bounty findings. Exploitation details stay in the private report;
regression tests in `tests/test_security_*.py` describe the guarded behaviour.

| ID | Finding | Status | Change | Tests |
|----|---------|--------|--------|-------|
| SEC-001 | Order history/order access via unverified phone alias | Fixed | Phone-linked history only for a caller who proved the number; no verification or partner-link inheritance by phone; partner profile API rejects another client's registered phone | `test_security_phone_alias.py` |
| SEC-002 | Live customer locations visible to any new partner session | Fixed | Pins only for complete partners allowed to take orders, radius capped (service radius + 5 km, max 100 km); pins and offers carry a ~1 km area, locality and distance; exact point, address and comment only after assignment | `test_security_phone_alias.py`, `test_security_partner_access.py` |
| SEC-003 | Telegram OTP proved a typed number, not ownership | Fixed | Bot `/phone` with `request_contact`; only the sender's own contact is stored; Telegram OTP requires that contact number (`POMICH_OTP_REQUIRE_TELEGRAM_CONTACT`, on in production) | `test_security_telegram_contact.py` |
| SEC-004 | Ops login token also signed all partner/admin sessions | Fixed | `POMICH_ADMIN_SESSION_SECRET` / `POMICH_PROVIDER_SESSION_SECRET` sign sessions; tokens only authenticate bootstrap; production rejects equal values | `test_security_session_keys.py` |
| SEC-005 | Telegram chat session without signed user | Fixed | Signed user of that chat required; production refuses when bots are not configured | `test_security_telegram_session.py` |
| SEC-006 | Unsolicited OTP codes | Fixed | Daily cap per phone (`POMICH_OTP_MAX_SENDS_PER_PHONE_PER_DAY`, default 10); "never share the code" warning | `test_security_telegram_contact.py` |
| SEC-007 | Unbounded guest profiles | Fixed | Hourly retention purges idle guests (`POMICH_GUEST_RETENTION_DAYS`, default 7); fixed a datetime bug that made the purge fail | `test_security_partner_access.py` |
| SEC-008 | Legacy password hashes / plaintext passwords in env | Partly fixed | Deploy templates write Argon2id only; `scripts/ops/hash_account_passwords.py` migrates plaintext; legacy `sha256:` accounts need a new password, then remove the sha256 branch | `test_security_password_migration.py` |

Also: partner admin approval gate (`POMICH_REQUIRE_PARTNER_APPROVAL`), support endpoints authenticate before the order lookup.

## Release runbook

1. Back up PostgreSQL first (`docs/BACKUP_RECOVERY.md`) and confirm a restorable snapshot.
2. Add `POMICH_ADMIN_SESSION_SECRET` and `POMICH_PROVIDER_SESSION_SECRET` (new random values, different from the tokens). All partner/admin sessions are signed anew: users log in again.
3. Run `python3 scripts/ops/hash_account_passwords.py /opt/pomich/.env.production`, then with `--apply`; give sha256 accounts new passwords.
4. Deploy. Telegram OTP now needs the user's shared contact: announce "/phone → Поділитися номером" to pilot users.
5. In the admin panel approve existing partners, then set `POMICH_REQUIRE_PARTNER_APPROVAL=1` and restart.
6. Smoke: health, client order → partner accept → completion with test accounts; partner pins show an area; Telegram `/phone` saves a contact.

Integration follow-up: production requires distinct bootstrap and role signing secrets; OTP confirmation is bound to its requesting account and current destination; email confirmation does not verify a phone. Forwarded contact messages are rejected. Nginx hides its version and GitHub Actions are pinned to reviewed official repository commit SHAs.

Release gates remain open: full independent review, Linux visual baselines, PostgreSQL/PostGIS integration and container scan, verified production backup/restore, production signing-key provisioning, and verified partner-contact display. Do not treat this document or a successful local unit test run as deployment approval. Partner approval stays disabled until existing partners have been reviewed.

# Security audit — POMICH (2026-09)

Code fixes in this branch address the highest-risk findings below. Remaining items need ops rotation or follow-up PRs.

## Fixed in this PR

| Finding | Change |
|---------|--------|
| Hardcoded `*-2026` secrets in `deploy.py` / `server_ops.py` | Generate `secrets.token_urlsafe` / Fernet keys; preserve existing remote values when safe |
| Known deploy defaults accepted by `is_configured_secret` | Reject `pomich-*-2026` and related fragments; require `POMICH_ENCRYPTION_KEY` in production |
| Guest session IDOR / profile overwrite | Never apply request body fields; never mint under client-chosen id; restore only if profile already persisted; reject `customer-web` |
| Shared bootstrap → any `providerId` | Documented as ops-only; prefer login/self-session. Token compare is now constant-time. **Rotate** if leaked. |
| Non-constant-time bootstrap token compare | `hmac.compare_digest` for admin/provider bootstrap headers |
| SPA catch-all returned `index.html` for `/.env`, `/.git` | Fast 404 for sensitive scanner paths |
| OTP codes printed when SMTP missing | Log target only, never the code |
| Phone-login user enumeration | Unknown phone returns masked success on send; confirm uses generic `login_failed` |

## Still open (ops / follow-up)

1. **Rotate production secrets** if the live `.env.production` still uses `pomich-*-secret-2026` / `pomich-db-pass-2026` / plaintext account passwords from older deploys.
2. **Shared `POMICH_PROVIDER_TOKEN`** still issues a session for any *existing* provider — treat as ops bootstrap only; prefer account login / self-session. Long-term: bind bootstrap to a single ops role or remove it. *(2026-10: mint for non-existent ids rejected.)*
3. **CORS** `allow_origin_regex` for `*.trycloudflare.com` + credentials remains broad for tunnels (disabled in production).
4. **Tokens in query strings** (`adminToken`, `providerToken`, `access_token`) — migrate fully to headers/storage / WS protocol.
5. **Password storage** — prefer `passwordHash=sha256:` (or better, salted) everywhere; add login rate limits.
6. **Public `/providers/{id}/public` phone/telegram** — ~~product decision~~ **redacted 2026-10** (same bar as map pins).
7. **Legacy Flask shim** — removed as a dependency; `bot/app.py` / `bot/routes.py` are stubs pointing at FastAPI.
8. Dead backend routes still present (ukraine import, verification submit, legacy `/offers/{id}/accept`) — unused by FE after this PR but not removed from API yet.
9. **Guest restore-by-id** — knowing a persisted `guest-<uuid>` still mints a bearer; prefer HttpOnly cookie restore only (see `docs/AUDIT_2026-10-01.md`).

## Dead code removed (frontend)

- Unused API wrappers: `getOrders`, `importUkraineProviders`, `submitCustomerVerification`, `submitProviderVerification`
- Unused helpers: `clearHiddenAdminHash`, `usePomichThemeOptional`, `isOpenRequestPin`

## Secrets / repo hygiene

- No live Fernet keys, bot tokens, or SSH passwords found committed on this remote (`.env` is not in git history here).
- `.env*`, `.env.deploy` remain gitignored.
- Production provider bot token was rotated on the server (2026-10-06); never commit bot tokens.
- `.env.example` uses `POMICH_SSH_HOST=your-server-ip` (no public VPS IP).
- CSP is emitted by `bot/security_headers.py` and mirrored at the nginx edge (`deploy/nginx/pomich.help.conf`).
