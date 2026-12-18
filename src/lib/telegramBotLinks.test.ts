import { expect, it } from "vitest"
import { customerTelegramUsername } from "./telegramBotLinks"

it("uses the retained bot only in the shared server mode", () => {
  const flag = document.createElement("meta")
  flag.name = "pomich-telegram-single-bot"
  flag.content = "1"
  document.head.append(flag)
  try {
    expect(customerTelegramUsername()).toBe("pomich_help_bot")
    flag.content = "0"
    expect(customerTelegramUsername()).toBe("pomich_ua_bot")
  } finally {
    flag.remove()
  }
})
