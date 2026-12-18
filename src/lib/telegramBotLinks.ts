const SHARED_USERNAME = "pomich_help_bot"

export function usesSharedTelegramBot(): boolean {
  return typeof document !== "undefined" &&
    document.querySelector('meta[name="pomich-telegram-single-bot"]')?.getAttribute("content") === "1"
}

export function customerTelegramUsername(): string {
  return usesSharedTelegramBot() ? SHARED_USERNAME : "pomich_ua_bot"
}
