import { SecondaryButton } from "../ui/SecondaryButton"
import { PrimaryButton } from "../ui/PrimaryButton"
import Icon from "../ui/Icon"
import { type OrderResponse } from "../../api/client"
import LazyRouteMap from "../map/LazyRouteMap"
import { type Point, type OrderStatus } from "../../lib/constants"
import { normalizeOrderStatus } from "../../lib/orderStatus"
import type { MapTileTheme } from "../../lib/theme"
import { orderNumberLabel } from "../../lib/orderNumber"
import { providerStatusConfirmations, BORDER, MUTED, CARD, CustomerContact, ScreenLayout, Header } from "./ProviderFlowUi"

type Props = {
  activeOrder: OrderResponse | undefined
  orderAdvancing: boolean
  offerError: string | undefined
  advanceProviderOrder: (status: keyof typeof providerStatusConfirmations) => void
  providerLocation: Point
  providerSpeedMps: number | null
  providerRecenterTrigger: number
  mapTileTheme: MapTileTheme
}

export default function NavigationStep({ activeOrder, orderAdvancing, offerError, advanceProviderOrder, providerLocation, providerSpeedMps, providerRecenterTrigger, mapTileTheme }: Props) {
  const activeStatus = normalizeOrderStatus(activeOrder?.status)
  const nextStatus: OrderStatus = activeStatus === "price_confirmed" || activeStatus === "assigned" || activeStatus === "accepted" ? "en_route" : "arrived"
  const hasLiveGps = Number.isFinite(providerLocation.lat) && Number.isFinite(providerLocation.lng)
  // Never fall back to hardcoded Uzhhorod demo points — that drew a fake blue destination
  // and/or routed to the wrong pickup after accept.
  const routePickup = activeOrder?.customerCoordinates
  const routeDestination = activeOrder?.destinationCoordinates
  const customerLabel = activeOrder?.customerLocation?.trim() || "Адресу не вказано — орієнтуйтеся на точку на карті"
  const navigatorHref = routePickup
    ? `https://www.google.com/maps/dir/?api=1&destination=${routePickup.lat},${routePickup.lng}&travelmode=driving`
    : undefined
  return (
    <ScreenLayout
      footer={
        <>
          <PrimaryButton
            label={activeStatus === "en_route" ? "Я на місці" : "Їду до клієнта"}
            loading={orderAdvancing}
            loadingLabel={activeStatus === "en_route" ? "Оновлюємо…" : "Виїжджаємо…"}
            disabled={!activeOrder?.id || activeStatus === "accepted"}
            onClick={() => void advanceProviderOrder(nextStatus)}
          />
          <SecondaryButton
            label={orderAdvancing ? "Скасовуємо…" : "Скасувати заявку"}
            danger
            disabled={orderAdvancing}
            onClick={() => {
              void advanceProviderOrder("cancelled")
            }}
          />
        </>
      }
    >
      <Header title="Маршрут до клієнта" subtitle={activeOrder?.id ? `Активна заявка ${orderNumberLabel(activeOrder.id)}` : "Активне замовлення"} status={activeStatus === "en_route" ? "en_route" : "price_confirmed"} showThemeToggle={false} compactToggle />
      <div style={{ padding: "0 16px 16px", display: "grid", gap: 12 }}>
        <CustomerContact order={activeOrder} />
        {routePickup ? (
          <LazyRouteMap
            pickup={routePickup}
            destination={routeDestination}
            providerPosition={hasLiveGps ? providerLocation : undefined}
            subtitle={hasLiveGps ? "Ваша GPS-позиція" : "Очікуємо геолокацію"}
            mapTileTheme={mapTileTheme}
            geoSpeedMps={providerSpeedMps}
            recenterTrigger={providerRecenterTrigger}
          />
        ) : (
          <div style={{ background: CARD, borderRadius: 18, border: `1px solid ${BORDER}`, padding: 14, color: MUTED, fontWeight: 700 }}>
            Немає координат клієнта для побудови маршруту. Оновіть заявку або попросіть клієнта надіслати геолокацію ще раз.
          </div>
        )}
        <div style={{ background: "var(--pomich-accent-panel-bg)", color: "#fff", borderRadius: 18, padding: 16 }}>
          <div style={{ fontWeight: 950, fontSize: 20 }}>{hasLiveGps ? "Навігація за GPS" : "Немає GPS"}</div>
          <div style={{ color: "#CBD5E1", marginTop: 6, fontWeight: 700 }}>Клієнт: {customerLabel}</div>
          <div style={{ color: "#CBD5E1", marginTop: 8, fontWeight: 700, lineHeight: 1.4 }}>
            {hasLiveGps
              ? "Клієнт бачить вашу позицію, поки ця сторінка відкрита."
              : "Увімкніть геолокацію, щоб клієнт бачив, що ви в дорозі."}
          </div>
        </div>
        {navigatorHref ? (
          <a className="pomich-flow-secondary-btn" href={navigatorHref} target="_blank" rel="noopener noreferrer">
            <Icon name="map" size={18} />
            Відкрити в навігаторі
          </a>
        ) : null}
        {offerError ? <div style={{ background: "var(--pomich-error-bg)", color: "var(--pomich-error-text)", borderRadius: 14, padding: 12, fontWeight: 800 }}>{offerError}</div> : null}
      </div>
    </ScreenLayout>
  )
}
