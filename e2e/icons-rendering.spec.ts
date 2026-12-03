import { expect, test } from "@playwright/test"

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" })
  await page.addInitScript(() => { localStorage.clear(); sessionStorage.clear() })
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).pathname.startsWith("/api/")) return route.fulfill({ status: 503, body: "{}" })
    return route.continue()
  })
})

test("six service illustrations load and FAQ shows exactly one expand or collapse icon", async ({ page }) => {
  await page.goto("/")
  await page.getByRole("button", { name: "Погоджуюсь", exact: true }).click()

  const artwork = page.locator(".landing-service-tile .pomich-service-artwork")
  await expect(artwork).toHaveCount(6)
  const crops = await artwork.evaluateAll((nodes) => nodes.map((node) => {
    const { backgroundImage, backgroundPosition, backgroundSize } = getComputedStyle(node)
    return { backgroundImage, backgroundPosition, backgroundSize, width: node.getBoundingClientRect().width }
  }))
  expect(crops.map(({ backgroundPosition }) => backgroundPosition)).toEqual([
    "0% 0%", "50% 0%", "100% 0%", "0% 100%", "50% 100%", "100% 100%",
  ])
  expect(crops.every(({ backgroundImage, backgroundSize, width }) =>
    backgroundImage.includes("/pomich-service-objects.webp") && backgroundSize === "300% 200%" && width >= 72
  )).toBe(true)
  expect(await page.evaluate(async () => {
    const sprite = new Image()
    sprite.src = "/pomich-service-objects.webp"
    await sprite.decode()
    return sprite.naturalWidth / sprite.naturalHeight
  })).toBe(3 / 2)

  const tile = page.locator(".landing-service-tile").first()
  await tile.focus()
  await page.keyboard.press("Shift+Tab")
  await page.keyboard.press("Tab")
  await expect(tile).toBeFocused()
  await expect(tile).toHaveCSS("outline-style", "solid")

  const question = page.locator(".landing-faq__item").first()
  const summary = question.locator("summary")
  await summary.scrollIntoViewIfNeeded()
  await expect(question.locator(".landing-faq__expand")).toBeVisible()
  await expect(question.locator(".landing-faq__collapse")).toBeHidden()
  await summary.click()
  await expect(question.locator(".landing-faq__expand")).toBeHidden()
  await expect(question.locator(".landing-faq__collapse")).toBeVisible()
  await summary.click()
  await expect(question.locator(".landing-faq__expand")).toBeVisible()
  await expect(question.locator(".landing-faq__collapse")).toBeHidden()
})

test("legal consent notice has a bounded height and leaves the bottom action area clear", async ({ page }) => {
  await page.goto("/")
  const notice = page.getByRole("dialog", { name: "Угода та конфіденційність" })
  await expect(notice).toBeVisible()
  const box = await notice.boundingBox()
  const viewport = page.viewportSize()!
  expect(box).not.toBeNull()
  expect(box!.height).toBeLessThan(viewport.height / 2)
  expect(box!.y).toBeGreaterThanOrEqual(0)
  expect(box!.y + box!.height).toBeLessThan(viewport.height - 72)
  await page.getByRole("button", { name: "Погоджуюсь", exact: true }).click()
  await expect(notice).toHaveCount(0)
})
