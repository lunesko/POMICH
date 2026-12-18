# Staged transition to @pomich_help_bot

The PR leaves existing behavior on by default. On staging, set
`POMICH_TELEGRAM_SINGLE_BOT=1` for the API and dispatch worker, with a retained
provider bot token and its webhook secret. Use a dedicated test bot/token on
staging so Telegram's single webhook per bot is never moved off production;
when using the repo's ops setup script, its username check intentionally
prevents configuration of any account other than @pomich_help_bot in shared mode.
For a staging test bot, configure its private staging webhook separately and
do not publish the resulting test URLs. Use `/api/telegram/provider/webhook`.
The customer and legacy webhook routes reject updates in shared mode. Do not
copy the same token into two variables.

- Before release, check private /start, both role buttons, order creation,
  existing-account sign-in, OTP delivery and cleanup, and partner offers,
  duty and status. Include users with both roles, clients who used only the
  old bot, and users without partner registration. No settings or real
  messages are touched by the automated tests.
- Clients who only used the old bot should open the new bot from the existing
  OTP panel and press Start. The phone button prompts them to share their own
  Telegram contact before retrying. Do not create another account just to
  switch bots. Existing accounts still use the same Telegram subject and
  their existing phone verification flow; no batch rebinding by typed phone.
- After staging and approval, roll out one runtime configuration to the API
  and worker. Confirm the production token matches the retained bot and only
  the existing provider webhook is registered for that token. The ops script
  sets a neutral Mini App menu; the /start message links to both roles.
- Keep the old token/webhook available during the rollback window, but do not
  route OTP to it when shared mode is on. Disable its webhook only after the
  real client and partner smoke tests pass and release ownership approves it.
- To roll back before retirement, unset the flag for API and worker and restore
  the two-bot menu/command setup; clear no user or order data. Check both sets of
  login links and the old webhook's health. Do not delete Telegram accounts,
  stored sessions or order history. Abandoned old in-flight codes can expire.
