import Icon from "../ui/Icon"
import { useState } from "react"
import { type ProviderAvailability } from "../../api/client"
import { RideScreen } from "../layout/RideScreen"
import ServiceIcon from "../ui/ServiceIcon"
import ServiceArtwork from "../ui/ServiceArtwork"
import { type ServiceKey } from "../../lib/pomichDomain"
import { homeProblemCards, homeOtherProblemCards, nearbyProvidersFor, type Point } from "../../lib/constants"
import { CitySelect } from "../ui/CitySelect"
import { BRAND, CARD, SELECTED, StepBadge, LocationRow, SheetDivider, CurrentLocationCard, AvailabilityPanel } from "./CustomerFlowUi"

export default function HomeStep({
  pickup,
  locationLabel,
  serviceCity,
  providers,
  providersLoading,
  geoLoading,
  geoError,
  recenterTrigger,
  geoSpeedMps = null,
  onRetryGeo,
  onOpenGeoSettings,
  onServiceCityChange,
  onSelect,
}: {
  pickup: Point
  locationLabel: string
  serviceCity: string
  providers: ProviderAvailability[]
  providersLoading: boolean
  geoLoading: boolean
  geoError?: string
  recenterTrigger: number
  geoSpeedMps?: number | null
  onRetryGeo: () => void
  onOpenGeoSettings?: () => void
  onServiceCityChange: (city: string) => void
  onSelect: (service: ServiceKey) => void
}) {
  const nearby = nearbyProvidersFor(pickup, providers)
  const [showOtherProblems, setShowOtherProblems] = useState(false)

  const problemGrid = (
    <div className="pomich-problem-grid">
      {homeProblemCards.map((card, index) => (
        <button
          key={card.key}
          type="button"
          onClick={() => onSelect(card.key)}
          className="pomich-problem-card"
          style={{ animationDelay: `${index * 50}ms`, opacity: 1 }}
        >
          <span className="pomich-problem-card__icon" aria-hidden="true">
            <ServiceArtwork service={card.key} />
          </span>
          <span className="pomich-problem-card__label">{card.label}</span>
          <span className="pomich-problem-card__hint">{card.hint}</span>
        </button>
      ))}
    </div>
  )

  return (
    <RideScreen
      pickup={pickup}
      providers={nearby}
      showDirectoryProviders={false}
      mapSubtitle={locationLabel}
      defaultSnap="collapsed"
      recenterTrigger={recenterTrigger}
      geoSpeedMps={geoSpeedMps}
      onRetryGeo={onRetryGeo}
      geoLoading={geoLoading}
      geoError={geoError}
    >
      <div data-sheet-full className="pomich-home-sheet">
        <div className="pomich-home-sheet__intro">
          <StepBadge step={1} label="Оберіть проблему" />
          <h2 className="pomich-home-sheet__title">Що сталося?</h2>
          <p className="pomich-home-sheet__subtitle">Оберіть проблему — підтвердимо місце і знайдемо партнера поруч.</p>
        </div>

        <div className="pomich-sheet-section-head">
          <div className="pomich-sheet-section-title">Швидка допомога</div>
          <div className="pomich-sheet-badge" style={{ background: nearby.length > 0 ? SELECTED : "var(--pomich-warn-bg)", color: nearby.length > 0 ? BRAND : "var(--pomich-warn-text)" }}>
            {nearby.length > 0 ? `${nearby.length} поруч` : "підберемо"}
          </div>
        </div>

        {problemGrid}

        <div className="pomich-problem-other">
          <button
            type="button"
            className="pomich-problem-other__toggle"
            aria-expanded={showOtherProblems}
            onClick={() => setShowOtherProblems((open) => !open)}
          >
            Інша проблема
            <span aria-hidden="true">{showOtherProblems ? "▴" : "▾"}</span>
          </button>
          {showOtherProblems ? (
            <div className="pomich-flow-stack" style={{ marginTop: 6 }}>
              {homeOtherProblemCards.map((card) => (
                <button
                  key={card.key}
                  type="button"
                  onClick={() => onSelect(card.key)}
                  className="pomich-service-row"
                  style={{ background: CARD, opacity: 1 }}
                >
                  <span className="pomich-service-row__icon pomich-service-row__icon--artwork" aria-hidden="true">
                    <ServiceArtwork service={card.key} />
                  </span>
                  <span style={{ minWidth: 0 }}>
                    <span className="pomich-service-row__label">{card.label}</span>
                    <span className="pomich-service-row__hint">{card.hint}</span>
                  </span>
                  <span className="pomich-service-row__chevron" aria-hidden="true"><Icon name="arrow-right" size={18} /></span>
                </button>
              ))}
            </div>
          ) : null}
        </div>

        <div className="pomich-home-sheet__meta">
          <CurrentLocationCard
            locationLabel={locationLabel}
            geoLoading={geoLoading}
            geoError={geoError}
            onRefreshGeo={onRetryGeo}
            onOpenGeoSettings={geoError ? onOpenGeoSettings : undefined}
          >
            <SheetDivider />
            <div className="pomich-location-hint" aria-disabled="true">
              <LocationRow icon="flag" title="Куди везти або де ремонтувати" subtitle="Уточнимо після вибору послуги" />
            </div>
          </CurrentLocationCard>

          <CitySelect
            id="pomich-customer-home-city"
            value={serviceCity}
            onChange={onServiceCityChange}
            label="Місто сервісу"
          />

          <AvailabilityPanel pickup={pickup} providers={providers} loading={providersLoading} />
        </div>
      </div>

      <div data-sheet-peek>
        <div className="pomich-sheet-section-head" style={{ marginTop: 0, marginBottom: 0 }}>
          <div className="pomich-sheet-section-title" style={{ fontSize: "0.95rem" }}>Що сталося?</div>
          <div className="pomich-sheet-badge" style={{ background: nearby.length > 0 ? SELECTED : "var(--pomich-warn-bg)", color: nearby.length > 0 ? BRAND : "var(--pomich-warn-text)" }}>
            {nearby.length > 0 ? `${nearby.length} поруч` : "підберемо"}
          </div>
        </div>
        <div className="pomich-problem-grid pomich-problem-grid--peek">
          {homeProblemCards.map((card) => (
            <button
              key={card.key}
              type="button"
              onClick={() => onSelect(card.key)}
                            className="pomich-problem-card pomich-problem-card--peek"
              style={{ opacity: 1 }}
            >
              <span className="pomich-problem-card__icon" aria-hidden="true"><ServiceIcon service={card.key} size={32} /></span>
              <span className="pomich-problem-card__label">{card.label}</span>
            </button>
          ))}
        </div>
      </div>
    </RideScreen>
  )
}
