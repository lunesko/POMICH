import { expect, test } from "@playwright/test"

test("landing header follows the theme before and after scrolling", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" })
  await page.route("**/*", route => {
    const url = new URL(route.request().url())
    if (url.origin !== "http://127.0.0.1:4173" || url.pathname.startsWith("/api/")) return route.abort()
    return route.continue()
  })
  await page.goto("/")
  const header = page.locator(".pomich-landing-header")
  const toggle = header.getByRole("switch")
  await expect(toggle).toBeVisible()
  const isCompact = await header.getByRole("button", { name: "Меню", exact: true }).isVisible()
  const light = { background: "rgba(228, 235, 231, 0.88)", scrolled: "rgba(235, 241, 238, 0.96)", ink: "rgb(26, 35, 50)", menu: "rgb(236, 241, 238)" }
  const dark = { background: "rgba(10, 14, 18, 0.82)", scrolled: "rgba(8, 12, 14, 0.92)", ink: "rgb(248, 250, 252)", menu: "rgb(18, 22, 28)" }

  async function expectChrome(palette: typeof light, scrolled: boolean) {
    await expect(header).toHaveCSS("background-color", scrolled ? palette.scrolled : palette.background)
    if (isCompact) {
      const menuToggle = header.locator(".pomich-landing-header__menu-toggle")
      await expect(menuToggle).toHaveCSS("color", palette.ink)
      await menuToggle.click()
      const menu = header.locator(".pomich-landing-header__menu")
      await expect(menu).toHaveCSS("background-color", palette.menu)
      await expect(menu.getByRole("link", { name: "Головна" })).toHaveCSS("color", palette.ink)
      await header.locator(".pomich-landing-header__menu-backdrop").click({ position: { x: 3, y: 3 } })
      await expect(menu).toHaveCount(0)
    } else {
      await expect(header.getByRole("link", { name: "Головна" })).toHaveCSS("color", palette.ink)
      await expect(header.getByRole("button", { name: "Увійти", exact: true })).toHaveCSS("color", palette.ink)
    }
  }

  await expect(toggle).toHaveAttribute("aria-checked", "false")
  await expectChrome(light, false)
  await expect(header.getByRole("img", { name: "POMICH" })).toHaveAttribute("src", "/pomich-logo-transparent.png")
  await expect(header.locator(".pomich-brand-logo-dark__wordmark")).toHaveCount(0)
  await toggle.click()
  await expect(toggle).toHaveAttribute("aria-checked", "true")
  await expectChrome(dark, false)
  await expect(header.locator(".pomich-brand-logo-dark__wordmark")).toHaveCount(1)

  await page.locator(".pomich-landing").evaluate(el => {
    if (el.scrollHeight > el.clientHeight + 100) el.scrollTop = 260
    else window.scrollTo(0, 260)
  })
  await expect(header).toHaveClass(/is-scrolled/)
  await expectChrome(dark, true)
  await toggle.click()
  await expectChrome(light, true)
  await page.reload()
  await expect(toggle).toHaveAttribute("aria-checked", "false")
})
