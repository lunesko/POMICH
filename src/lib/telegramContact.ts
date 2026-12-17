import { getTelegramContext, telegramSupportsVersion } from "../telegram"

/** Accept personal Telegram usernames and existing profile URLs stored in partner profiles. */
export function telegramContactUrl(value?: string): string | undefined {
  const match = /^(?:@|https:\/\/t\.me\/)?([a-z][a-z0-9_]{0,31})\/?$/i.exec(value?.trim() ?? "")
  if (!match || /bot$/i.test(match[1]) || /^(?:joinchat|share|proxy|socks|login|iv|addstickers|addemoji|boost|c|s)$/i.test(match[1])) return undefined
  return `https://t.me/${match[1]}`
}

export function openTelegramContact(url: string) {
  const { isTelegram, webApp } = getTelegramContext()
  if (isTelegram && webApp?.openTelegramLink && telegramSupportsVersion(webApp, "6.1")) {
    webApp.openTelegramLink(url)
    return
  }
  window.location.assign(url)
}
