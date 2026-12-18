# POMICH: one Telegram bot

Keep @pomich_help_bot as the only active Telegram transport in single-bot mode. Drivers and partners keep their own flows and permissions; a Telegram identity alone issues only a customer session. Existing users re-open the retained bot and share their own phone if required. Do not migrate by matching unverified profile phones or turn off the old bot automatically.

Use an explicit backend switch on the retained provider token. The previous two-bot mode remains the rollback path. Use one existing provider webhook in single-bot mode, one bot menu with both entry points, and role-specific commands only against verified linked accounts. No SMS/OAuth changes, credentials or production changes in this PR.
