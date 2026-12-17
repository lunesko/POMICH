import { expect, it } from "vitest"
import { telegramContactUrl } from "./telegramContact"

it.each(["Partner_42", "@Partner_42", " https://t.me/Partner_42/ "])("opens the personal profile for %s", value => {
  expect(telegramContactUrl(value)).toBe("https://t.me/Partner_42")
})

it.each([undefined, "", "pomich_help_bot", "@POMICH_UA_BOT", "https://t.me/share", "Partner_42?start=order_1", "https://example.org/Partner_42"])("hides unusable contact %s", value => {
  expect(telegramContactUrl(value)).toBeUndefined()
})
