import { expect, test } from "@playwright/test"

const serviceCards = [
  ["Евакуатор", "tow"],
  ["Акумулятор", "battery"],
  ["Шиномонтаж", "wheel"],
  ["Пальне", "fuel"],
  ["Відкрити авто", "lockout"],
  ["Механік на дорозі", "mechanic"],
] as const

for (const [label, service] of serviceCards) {
  test(`opens ${label} from the landing and keeps the contact gate`, async ({ page, isMobile }) => {
    await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" })
    let orderWrites = 0
    await page.route("**/*", route => {
      const req = route.request()
      const url = new URL(req.url())
      if (url.pathname === "/api/orders" && req.method() === "POST") orderWrites += 1
      if (url.origin !== "http://127.0.0.1:4173" || url.pathname.startsWith("/api/")) return route.abort()
      return route.continue()
    })
    await page.goto("/")
    await page.getByRole("button", { name: "Погоджуюсь", exact: true }).click()
    const card = page.locator("#services").getByRole("button", { name: new RegExp(`^${label}`) })
    if (isMobile) {
      await card.tap()
    } else {
      await card.focus()
      await page.keyboard.press("Enter")
    }
    if (service === "tow") {
      await expect(page.getByRole("button", { name: "Підтвердити місце", exact: true })).toBeVisible()
    } else {
      await expect(page.getByText("Контакт для заявки", { exact: true })).toBeVisible()
    }
    await expect.poll(() => page.evaluate(() => {
      const key = Object.keys(sessionStorage).find((item) => item.startsWith("pomichDraft:"))
      return key ? JSON.parse(sessionStorage.getItem(key)!).selectedService : null
    })).toBe(service)
    expect(orderWrites).toBe(0)
  })
}
