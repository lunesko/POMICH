import { SecondaryButton } from "../ui/SecondaryButton"
import { PrimaryButton } from "../ui/PrimaryButton"
import { type OrderResponse } from "../../api/client"
import { type OrderStatus } from "../../lib/constants"
import { normalizeOrderStatus } from "../../lib/orderStatus"
import { providerStatusConfirmations, DARK, BORDER, MUTED, CARD, Timeline, CustomerOrderCard, ScreenLayout, Header } from "./ProviderFlowUi"

type Props = {
  activeOrder: OrderResponse | undefined
  orderAdvancing: boolean
  offerError: string | undefined
  advanceProviderOrder: (status: keyof typeof providerStatusConfirmations) => void
}

export default function ArrivedWorkStep({ activeOrder, orderAdvancing, offerError, advanceProviderOrder }: Props) {
  const activeStatus = normalizeOrderStatus(activeOrder?.status)
  const nextStatus: OrderStatus = activeStatus === "arrived" ? "in_progress" : "completed"
  return (
    <ScreenLayout
      footer={
        <>
          <PrimaryButton
            label={activeStatus === "arrived" ? "Почати роботу" : "Завершити"}
            loading={orderAdvancing}
            disabled={!activeOrder?.id}
            loadingLabel={activeStatus === "arrived" ? "Починаємо…" : "Завершуємо…"}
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
      <Header title={activeStatus === "in_progress" ? "Допомога триває" : "Ви на місці"} subtitle="Клієнт бачить ваш статус у POMICH" status={activeStatus === "in_progress" ? "in_progress" : "arrived"} showThemeToggle={false} compactToggle />
      <div style={{ padding: "8px 16px 16px", display: "grid", gap: 12 }}>
        <CustomerOrderCard order={activeOrder} />
        <div style={{ background: CARD, borderRadius: 18, border: `1px solid ${BORDER}`, padding: 14 }}>
          <Timeline status={activeStatus === "in_progress" ? "in_progress" : "arrived"} />
          <div style={{ fontWeight: 900, color: DARK, marginTop: 16 }}>Поточна дія</div>
          <div style={{ color: MUTED, fontWeight: 700, marginTop: 6 }}>
            {activeStatus === "arrived"
              ? "Натисніть «Почати роботу», коли починаєте допомогу клієнту."
              : "Підтвердіть завершення, коли допомогу надано."}
          </div>
        </div>
        {offerError ? <div style={{ background: "var(--pomich-error-bg)", color: "var(--pomich-error-text)", borderRadius: 14, padding: 12, fontWeight: 800 }}>{offerError}</div> : null}
      </div>
    </ScreenLayout>
  )
}
