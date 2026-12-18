const SHARED_USERNAME = "pomich_help_bot"

export function usesSharedTelegramBot(): boolean {
  return typeof document !== "undefined" &&
    document.querySelector('meta[name="pomich-telegram-single-bot"]')?.getAttribute("content") === "1"
}

export function telegramBotUsernameForRole(role: "customer" | "provider"): string {
  if (usesSharedTelegramBot()) {
    return document.querySelector('meta[name="pomich-telegram-single-bot"]')?.getAttribute("data-username") || SHARED_USERNAME
  }
  return role === "provider" ? SHARED_USERNAME : "pomich_ua_bot"
}

export function customerTelegramUsername(): string {
  return telegramBotUsernameForRole("customer")
}
