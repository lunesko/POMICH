import type { CSSProperties } from "react"
import { serviceIconHref, resolveServiceIcon } from "../../lib/icons"
import type { ServiceKey } from "../../lib/pomichDomain"

const ACCENT: Record<ServiceKey, string> = {
  tow: "#0C655D",
  battery: "#244DA9",
  wheel: "#9F4817",
  fuel: "#6234A9",
  lockout: "#9F295B",
  mechanic: "#416121",
}

const DARK_ACCENT: Record<ServiceKey, string> = {
  tow: "#86DFCE",
  battery: "#A3BDFF",
  wheel: "#FFD0AA",
  fuel: "#D3B9FF",
  lockout: "#FFB4D4",
  mechanic: "#C2E49A",
}

export default function ServiceIcon({ service, size = 28, className = "" }: {
  service?: string
  size?: number
  className?: string
}) {
  const key = resolveServiceIcon(service)
  return <svg className={`pomich-icon pomich-service-icon-svg ${className}`.trim()} viewBox="0 0 40 40"
    width={size} height={size} aria-hidden="true" focusable="false" style={{ "--pomich-service-ink": ACCENT[key], "--pomich-service-ink-dark": DARK_ACCENT[key] } as CSSProperties}>
    <use href={serviceIconHref(key)} />
  </svg>
}

export function serviceAccentColor(service: ServiceKey): string {
  return ACCENT[service] ?? ACCENT.mechanic
}
