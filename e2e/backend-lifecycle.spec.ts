import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

test('customer browser creates an order and observes real provider lifecycle', async ({ page, context }, testInfo) => {
  const seed = JSON.parse(readFileSync('test-results/e2e-session.json', 'utf8'))[testInfo.project.name]
  await context.addCookies([{ name: 'pomich_customer_session', value: seed.cookie,
    domain: '127.0.0.1', path: '/api/auth/browser/', httpOnly: true, sameSite: 'Lax' }])
  await page.addInitScript(customerId => {
    localStorage.setItem('pomichCustomerId', customerId)
    localStorage.setItem('pomichActiveAppRole', 'customer')
    if (sessionStorage.getItem('e2eDraftSeeded')) return
    sessionStorage.setItem('e2eDraftSeeded', '1')
    sessionStorage.setItem(`pomichDraft:${customerId}`, JSON.stringify({ savedAt: Date.now(),
      screen: 'location', selectedService: 'battery', addressLabel: 'Uzhhorod, test location',
      pickup: { lat: 48.6208, lng: 22.2879 },
      serviceDetails: { version: 1, service: 'battery', answers: { symptom: 'unknown', help: 'unknown' } },
    }))
  }, seed.customer.subjectId)
  // No route interception: browser, HTTP auth, application and PostgreSQL are real.
  await page.goto('/?role=customer')
  const cookieNotice = page.getByRole('button', { name: 'Погоджуюсь', exact: true })
  if (await cookieNotice.isVisible()) await cookieNotice.click()
  await page.getByRole('button', { name: 'Підтвердити місце', exact: true }).click()
  await page.getByRole('button', { name: 'Далі', exact: true }).click()
  const api = async (path: string, token: string, method = 'GET', body?: unknown) => page.evaluate(async ({ path, token, method, body }) => {
    const result = await fetch('/api' + path, { method, headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }) })
    return { status: result.status, data: await result.json() }
  }, { path, token, method, body })
  const providerId = seed.provider.subjectId
  const offline = await api(`/providers/${providerId}/presence`, seed.provider.accessToken, 'PATCH', { status: 'offline' })
  expect(offline.status).toBe(200)
  const created = page.waitForResponse(response => response.url().endsWith('/api/orders') && response.request().method() === 'POST')
  await page.getByRole('button', { name: /Надіслати заявку|Викликати допомогу|Підтвердити виклик/ }).last().click()
  const response = await created
  expect(response.status()).toBe(201)
  const order = await response.json()
  const presence = await api(`/providers/${providerId}/presence`, seed.provider.accessToken, 'PATCH', {
    status: 'online', location: { lat: 48.6209, lng: 22.2880 }, etaMinutes: 15,
  })
  expect(presence.status).toBe(200)
  expect(presence.data.status).toBe('online')
  let offer: { id: string; orderId: string } | undefined
  await expect.poll(async () => {
    const offers = await api(`/providers/${providerId}/offers`, seed.provider.accessToken)
    expect(offers.status).toBe(200)
    offer = offers.data.find((item: { orderId: string }) => item.orderId === order.id)
    return Boolean(offer)
  }, { timeout: 15_000, message: "Independent worker must dispatch the persisted order" }).toBe(true)
  if (!offer) throw new Error("worker did not create an offer")
  expect((await api(`/providers/${providerId}/offers/${offer.id}/accept`, seed.provider.accessToken, 'POST', { proposedPrice: 700 })).status).toBe(200)
  await expect(page.getByText(/700/).first()).toBeVisible({ timeout: 30_000 })
  await page.reload()
  await expect(page.getByText(`Заявка #${order.id.slice(0, 8)}…${order.id.slice(-4)}`, { exact: true })).toBeVisible()
  const chat = page.getByRole('button', { name: 'Чат', exact: true })
  await expect(chat).toBeVisible()
  // Capture the outbound recipient locally, without contacting a Telegram account.
  const chatUrl = 'https://t.me/pomich_e2e_partner'
  await page.route('https://t.me/**', route => route.fulfill({ body: 'Synthetic Telegram destination' }))
  await chat.click()
  await expect(page).toHaveURL(chatUrl)
  await page.goBack()
  const confirmation = page.waitForResponse(response => response.url().endsWith(`/orders/${order.id}/confirm-price`))
  await page.getByRole('button', { name: /Підтвердити ціну/ }).click()
  expect((await confirmation).status()).toBe(200)
  for (const status of ['en_route', 'arrived', 'in_progress', 'completed']) {
    const transition = await api(`/providers/${providerId}/orders/${order.id}/status`, seed.provider.accessToken, 'PATCH', { status })
    expect(transition.status, `${status}: ${JSON.stringify(transition.data)}`).toBe(200)
  }
  await expect(page.getByText(/Заявку завершено|Допомогу надано|Завершено/).first()).toBeVisible({ timeout: 30_000 })
  const stored = await api(`/orders/${order.id}`, seed.customer.accessToken)
  expect(stored.data.status).toBe('completed')
  expect(stored.data.statusHistory.map((item: { status: string }) => item.status)).toContain('price_confirmed')
  const another = await api('/orders', seed.customer.accessToken, 'POST', {
    service: 'battery', customerCoordinates: { lat: 48.6208, lng: 22.2879 },
    serviceDetails: { version: 1, service: 'battery', answers: { symptom: 'unknown', help: 'unknown' } },
  })
  expect(another.status).toBe(201)
  await page.evaluate(orderId => localStorage.setItem('pomichActiveOrder', JSON.stringify({ orderId, status: 'searching', updatedAt: Date.now() })), another.data.id)
  await page.reload()
  await page.getByRole('button', { name: 'Скасувати заявку', exact: true }).click()
  const cancelled = page.waitForResponse(response => response.url().endsWith(`/orders/${another.data.id}/cancel`))
  await page.getByRole('alertdialog').getByRole('button', { name: 'Скасувати заявку', exact: true }).click()
  expect((await cancelled).status()).toBe(200)
  expect((await api(`/orders/${another.data.id}`, seed.customer.accessToken)).data.status).toBe('cancelled')
})

test('web tow from the public service page survives closing the customer tab', async ({ context, page, request }, testInfo) => {
  const seed = JSON.parse(readFileSync('test-results/e2e-session.json', 'utf8'))[testInfo.project.name]
  const providerId = seed.provider.subjectId
  const partner = { Authorization: `Bearer ${seed.provider.accessToken}` }
  const support = { Authorization: `Bearer ${seed.support.accessToken}` }
  const phone = testInfo.project.name === 'mobile' ? '671112237' : '671112238'
  await page.goto('/evakuator')
  await page.getByRole('link', { name: 'Відкрити застосунок' }).click()
  await page.getByRole('button', { name: 'Погоджуюсь', exact: true }).click()
  await page.getByRole('button', { name: 'Підтвердити місце', exact: true }).click()
  const map = page.locator('.leaflet-container:visible').last()
  await expect(map).toBeVisible()
  // Select an exposed part of the map (the bottom sheet covers a different area on mobile).
  const point = await map.evaluate(el => {
    const box = el.getBoundingClientRect()
    for (let y = 60; y < Math.min(box.height, innerHeight); y += 24) {
      for (let x = 60; x < Math.min(box.width, innerWidth); x += 24) {
        const hit = document.elementFromPoint(box.left + x, box.top + y)
        if (hit && el.contains(hit) && !hit.closest('button,a,.leaflet-marker-icon,.leaflet-control')) return { x, y }
      }
    }
    throw new Error('No exposed map area')
  })
  await map.click({ position: point })
  await page.getByRole('button', { name: 'Підтверджую цю точку доставки' }).click()
  await page.getByRole('button', { name: 'Далі', exact: true }).click()
  await page.getByPlaceholder("Ваше ім'я").fill('Synthetic Tow Driver')
  await page.locator('.pomich-phone-field').fill(phone)
  await page.getByRole('button', { name: 'Зберегти профіль' }).click()
  const sent = page.waitForResponse(res => res.url().endsWith('/verify/send'))
  await page.getByRole('button', { name: 'Надіслати код у SMS' }).click()
  expect((await sent).status()).toBe(200)
  await page.getByPlaceholder('6 цифр').fill(readFileSync(`test-results/sms-380${phone}.txt`, 'utf8'))
  await page.getByRole('button', { name: 'Підтвердити', exact: true }).click()
  await page.getByRole('radio', { name: /Поломка/ }).click()
  await page.getByRole('radio', { name: /Так, колеса крутяться/ }).click()
  await page.getByRole('button', { name: 'Далі', exact: true }).click()
  const created = page.waitForResponse(res => res.url().endsWith('/api/orders') && res.request().method() === 'POST')
  await page.getByRole('button', { name: /Надіслати заявку|Викликати допомогу|Підтвердити виклик/ }).last().click()
  const response = await created
  expect(response.status()).toBe(201)
  const order = await response.json()
  expect(order.destinationCoordinates).not.toEqual(order.customerCoordinates)
  await page.close()

  const presence = await request.patch(`/api/providers/${providerId}/presence`, { headers: partner,
    data: { status: 'online', location: order.customerCoordinates, etaMinutes: 15 } })
  expect(presence.ok()).toBe(true)
  let offerId = ''
  await expect.poll(async () => {
    const res = await request.get(`/api/providers/${providerId}/offers`, { headers: partner })
    offerId = (await res.json()).find((item: { orderId: string }) => item.orderId === order.id)?.id
    return Boolean(offerId)
  }, { timeout: 20_000 }).toBe(true)
  const accepted = await request.post(`/api/providers/${providerId}/offers/${offerId}/accept`, {
    headers: partner, data: { proposedPrice: 740 },
  })
  expect(accepted.status()).toBe(200)
  const reopened = await context.newPage()
  const restored = reopened.waitForResponse(res => new URL(res.url()).pathname === `/api/orders/${order.id}` && res.ok())
  await reopened.goto('/')
  const customerView = await (await restored).json()
  await expect(reopened.getByRole('button', { name: /Підтвердити ціну/ })).toBeVisible()
  const partnerOrders = await request.get(`/api/providers/${providerId}/orders`, { headers: partner })
  const supportOrders = await request.get('/api/orders', { headers: support })
  for (const response of [partnerOrders, supportOrders]) {
    expect(response.ok()).toBe(true)
    const rows = (await response.json()).filter((row: { customerId: string }) => row.customerId === order.customerId)
    expect(rows).toHaveLength(1)
    for (const view of [rows[0], customerView]) {
      expect(view).toMatchObject({ id: order.id, status: 'accepted', assignedProviderId: providerId,
        customerCoordinates: order.customerCoordinates, destinationCoordinates: order.destinationCoordinates })
    }
  }
  expect((await request.patch(`/api/providers/${providerId}/orders/${order.id}/status`, {
    headers: partner, data: { status: 'cancelled' },
  })).ok()).toBe(true)
})
