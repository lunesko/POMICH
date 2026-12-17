import { PrimaryButton } from "../ui/PrimaryButton"
import { RideScreen } from "../layout/RideScreen"
import { ON_SITE_DESTINATION_LABEL, serviceRequiresDestination, type ServiceKey } from "../../lib/pomichDomain"
import { type Point } from "../../lib/constants"
import { serviceDetailRows, type ServiceDetails } from "../../lib/serviceDetails"
import { BORDER, MUTED, SUBTLE, SURFACE_TONE, StepBadge, StepBack, SheetHeading, LocationRow, SheetDivider } from "./CustomerFlowUi"

export default function ReviewStep({
  serviceLabel,
  serviceKey,
  addressLabel,
  destination,
  pickup,
  destinationPoint,
  serviceDetails,
  customerComment,
  onCustomerCommentChange,
  loading,
  hideBack,
  isTelegram,
  onConfirm,
  canSubmit,
  onBack
}: {
  serviceLabel: string
  serviceKey: ServiceKey
  addressLabel: string
  destination: string
  pickup: Point
  destinationPoint: Point
  serviceDetails: ServiceDetails
  customerComment: string
  onCustomerCommentChange: (value: string) => void
  loading: boolean
  hideBack?: boolean
  isTelegram?: boolean
  onConfirm: () => void
  canSubmit: boolean
  onBack: () => void
}) {
  const showDestination = serviceRequiresDestination(serviceKey) && Boolean(destination.trim())
  const onSiteLabel = !serviceRequiresDestination(serviceKey)
  const detailRows = serviceDetailRows(serviceDetails)
  const totalSteps = serviceRequiresDestination(serviceKey) ? 5 : 4

  return (
    <RideScreen
      pickup={pickup}
      mapSubtitle="Чернетка — перевірка заявки"
    >
      <StepBadge step={totalSteps} total={totalSteps} label="Перевірте заявку" />
      <StepBack onBack={onBack} hide={hideBack} />
      <SheetHeading title="Перевірте заявку" subtitle="Партнер запропонує ціну. Ви окремо підтвердите її перед виїздом; до цього можете відмовитися." />

      <div style={{ marginTop: 16, border: `1px solid ${BORDER}`, borderRadius: 18, padding: "4px 14px", background: SURFACE_TONE }}>
        <LocationRow icon="wrench" title="Послуга" subtitle={serviceLabel} active />
        <SheetDivider />
        <LocationRow icon="pin" title="Де ви" subtitle={addressLabel} />
        {showDestination ? (
          <>
            <SheetDivider />
            <LocationRow icon="flag" title="Куди" subtitle={destination} />
          </>
        ) : onSiteLabel ? (
          <>
            <SheetDivider />
            <LocationRow icon="wrench" title="Куди" subtitle={ON_SITE_DESTINATION_LABEL} />
          </>
        ) : null}
        {detailRows.length > 0 ? <SheetDivider /> : null}
        {detailRows.map((row, index) => (
          <div key={row.label}>
            {index > 0 ? <SheetDivider /> : null}
            <LocationRow icon={index === 0 ? "car" : "info"} title={row.label} subtitle={row.value} />
          </div>
        ))}
      </div>

      <label className="pomich-form-field" style={{ marginTop: 14 }}>
        <span style={{ color: MUTED, fontSize: "var(--pomich-text-xs)", fontWeight: 850 }}>{serviceKey === "mechanic" && serviceDetails.answers.issue === "other" ? "Опис несправності * (щонайменше 5 символів)" : "Коментар до заявки (необов’язково)"}</span>
        <textarea
          value={customerComment}
          onChange={(event) => onCustomerCommentChange(event.target.value.slice(0, 500))}
          onFocus={(event) => {
            if (typeof event.target?.scrollIntoView === "function") {
              setTimeout(() => event.target.scrollIntoView({ behavior: "smooth", block: "center" }), 150)
            }
          }}
          placeholder="Наприклад: авто на паркінгу біля входу, ключі в салоні…"
          maxLength={500}
          className="pomich-comment-field"
        />
        <span style={{ color: SUBTLE, fontSize: "var(--pomich-text-xs)", fontWeight: 700, textAlign: "right" }}>{customerComment.length}/500</span>
      </label>

      <div style={{ marginTop: 12, background: "var(--pomich-info-bg)", color: "var(--pomich-info-text)", borderRadius: 14, padding: 12, fontSize: 13, fontWeight: 800, lineHeight: 1.45 }}>
        Після надсилання заявки перевірені партнери побачать ваше місцезнаходження, відстань і зможуть прийняти її.
      </div>

      {serviceKey === "fuel" ? <p role="status">{serviceDetails.answers.fuelType === "unknown" ? "Тип пального потрібно уточнити з партнером до доставки. " : ""}Вартість пального оплачується окремо від доставки.</p> : null}
      <div style={{ marginTop: 16 }}>
        {isTelegram ? null : <PrimaryButton label="Надіслати заявку" onClick={onConfirm} loading={loading} disabled={loading || !canSubmit || (serviceKey === "mechanic" && serviceDetails.answers.issue === "other" && customerComment.trim().length < 5)} />}
      </div>
    </RideScreen>
  )
}
