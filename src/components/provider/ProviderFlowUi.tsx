import ServiceIcon from "../ui/ServiceIcon"
import { openTelegramContact, telegramContactUrl } from "../../lib/telegramContact"
import { StatusPill } from "../ui/StatusPill"
import { SecondaryButton } from "../ui/SecondaryButton"
import Icon from "../ui/Icon"
import { type OrderResponse } from "../../api/client"
import { getServiceLabel, type OrderStatus } from "../../lib/constants"
import { FormFooterBar, FormHeader } from "../layout/FormContainer"

export const providerStatusConfirmations = {
  en_route: { title: "Виїжджаєте до клієнта?", description: "Клієнт побачить, що ви вже в дорозі.", confirmLabel: "Виїжджаю" },
  arrived: { title: "Ви вже на місці?", description: "Клієнт побачить, що ви прибули за адресою заявки.", confirmLabel: "Я на місці" },
  in_progress: { title: "Почати роботу?", description: "Клієнт побачить, що ви розпочали роботу.", confirmLabel: "Почати роботу" },
  completed: { title: "Завершити замовлення?", description: "Підтвердьте, що допомогу надано. Після завершення відновити замовлення неможливо.", confirmLabel: "Завершити замовлення" },
  cancelled: { title: "Скасувати заявку?", description: "Клієнт одразу побачить скасування та отримає сповіщення.", confirmLabel: "Скасувати заявку", cancelLabel: "Продовжити роботу", danger: true },
} as const

export function SheetHeading({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div>
      <div style={{ fontSize: 22, fontWeight: 950, color: DARK, letterSpacing: "-0.03em" }}>{title}</div>
      {subtitle ? <div style={{ marginTop: 6, color: MUTED, fontWeight: 700, fontSize: 13, lineHeight: 1.35 }}>{subtitle}</div> : null}
    </div>
  )
}

export const BRAND = "var(--pomich-brand)"
export const DARK = "var(--pomich-text)"
export const BG = "var(--pomich-bg)"
export const BORDER = "var(--pomich-border)"
export const MUTED = "var(--pomich-muted)"
export const SUBTLE = "var(--pomich-subtle)"
export const CARD = "var(--pomich-card-bg)"
export const SELECTED = "var(--pomich-selected-bg)"
export const SURFACE_TONE = "var(--pomich-service-tone-default)"
export const GHOST = "var(--pomich-ghost-bg)"

export function resolveSessionProviderId(session: { providerId?: string; subjectId?: string }, fallback: string) {
  return String(session.providerId || session.subjectId || fallback).trim() || fallback
}

export function Timeline({ status }: { status: OrderStatus }) {
  const steps: Array<{ status: OrderStatus; label: string }> = [
    { status: "searching", label: "Пошук" },
    { status: "accepted", label: "Ціна" },
    { status: "price_confirmed", label: "Підтверджено" },
    { status: "en_route", label: "У дорозі" },
    { status: "arrived", label: "На місці" },
    { status: "in_progress", label: "Робота" },
    { status: "completed", label: "Готово" },
  ]
  const currentIndex = status === "cancelled" ? -1 : Math.max(0, steps.findIndex((step) => step.status === status))

  return (
    <div style={{ display: "grid", gridTemplateColumns: `repeat(${steps.length}, 1fr)`, gap: 6 }}>
      {steps.map((step, index) => {
        const active = index <= currentIndex
        return (
          <div key={step.status} style={{ minWidth: 0 }}>
            <div style={{ height: 5, borderRadius: 999, background: active ? BRAND : BORDER }} />
            <div style={{ marginTop: 5, fontSize: 11, color: active ? DARK : MUTED, fontWeight: 800, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{step.label}</div>
          </div>
        )
      })}
    </div>
  )
}

export function CustomerOrderCard({ order }: { order?: OrderResponse }) {
  const price = order?.partnerProposedPrice
  return (
    <div style={{ background: CARD, border: `1px solid ${BORDER}`, borderRadius: 18, padding: 14, display: "grid", gap: 8 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
        <div style={{ width: 48, height: 48, borderRadius: 14, background: SELECTED, display: "flex", alignItems: "center", justifyContent: "center", flex: "none" }}>
          <ServiceIcon service={order?.service} size={30} />
        </div>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontWeight: 900, color: DARK }}>{order?.customerName?.trim() || "Клієнт"}</div>
          <div style={{ fontSize: 13, color: MUTED, marginTop: 2, fontWeight: 700 }}>
            {[getServiceLabel(order?.service), typeof price === "number" ? `${price} ₴` : null].filter(Boolean).join(" · ")}
          </div>
        </div>
      </div>
      <div style={{ fontSize: 13, color: MUTED, fontWeight: 700, overflowWrap: "anywhere" }}>
        Адреса: {order?.customerLocation?.trim() || "не вказано — орієнтуйтеся на точку на карті"}
      </div>
      {order?.customerComment?.trim() ? (
        <div style={{ fontSize: 13, color: MUTED, fontWeight: 700, overflowWrap: "anywhere" }}>Коментар: {order.customerComment.trim()}</div>
      ) : null}
      <CustomerContact order={order} />
    </div>
  )
}

export function CustomerContact({ order }: { order?: OrderResponse }) {
  const identity = order?.customerIdentity
  const url = identity?.type === "telegram" ? telegramContactUrl(identity.username) : undefined
  return url ? <SecondaryButton label="Чат із клієнтом" onClick={() => openTelegramContact(url)} /> : null
}

export function ScreenLayout({ children, footer, className = "" }: { children: React.ReactNode; footer?: React.ReactNode; className?: string }) {
  return (
    <div className={`pomich-themed-shell pomich-screen-layout ${className}`.trim()} style={{ width: "100%", maxWidth: "100%", minWidth: 0, height: "100%", minHeight: "100%", display: "flex", flexDirection: "column", overflowX: "hidden" }}>
      <div className="pomich-screen-layout__content" style={{ flex: 1, minWidth: 0, overflow: "auto", overflowX: "hidden" }}>{children}</div>
      {footer ? <FormFooterBar>{footer}</FormFooterBar> : null}
    </div>
  )
}

export function Header({
  title,
  subtitle,
  onBack,
  status,
  showThemeToggle: _showThemeToggle,
  compactToggle: _compactToggle,
}: {
  title: string
  subtitle?: string
  onBack?: () => void
  status?: OrderStatus
  showThemeToggle?: boolean
  compactToggle?: boolean
}) {
  return (
    <FormHeader>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
          {onBack ? <button type="button" aria-label="Назад" onClick={onBack} className="pomich-back-btn"><Icon name="arrow-left" /></button> : null}
          <div style={{ minWidth: 0 }}>
            <div className="pomich-header-title">{title}</div>
            {subtitle ? <div className="pomich-header-subtitle">{subtitle}</div> : null}
          </div>
        </div>
        {status ? <StatusPill status={status} /> : null}
      </div>
    </FormHeader>
  )
}
