import L from "leaflet"
import type { ProviderAvailability } from "../../api/client"
import { getDirectoryPrimarySpecialty } from "../../lib/constants"
import { iconMarkup } from "../../lib/icons"
import type { ServiceKey } from "../../lib/pomichDomain"
import "./mapMarkers.css"

type MapMarkerTone = "pickup" | "destination" | "partner" | "live-provider" | "user-location" | "request" | "directory" | "directory-cluster"

function marker(tone: MapMarkerTone, glyph: string, size = 32, accent?: string): L.DivIcon {
  // Only immutable application icon markup and fixed palette values enter Leaflet HTML.
  return L.divIcon({
    className: `pomich-map-marker pomich-${tone}-marker`,
    html: `<span class="pomich-map-marker__disc"${accent ? ` style="--map-marker-accent:${accent}"` : ""} aria-hidden="true">${glyph}</span>`,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    popupAnchor: [0, -size / 2],
  })
}

function mapGlyph(paths: string): string {
  return `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${paths}</svg>`
}

const target = mapGlyph('<circle cx="12" cy="12" r="6.5"/><circle cx="12" cy="12" r="2.6" fill="currentColor" stroke="none"/>')
const flag = mapGlyph('<path d="M5.5 20V4.5M5.5 5c4-3.5 7 3.2 13.5-.6v9.2c-6.5 3.8-9.5-2.9-13.5.6"/>')
const vehicle = mapGlyph('<path d="M3 16v-3.5l2-2 1.8-4h8.4l2.8 5 2.5 1.5v3H3Zm3-5h10.8M6.5 16v2m10-2v2"/>')
const user = mapGlyph('<circle cx="12" cy="12" r="4" fill="currentColor" stroke="none"/>')

export const pickupIcon = marker("pickup", target)
export const destinationIcon = marker("destination", flag)
export const partnerIcon = marker("partner", vehicle)
export const liveProviderIcon = marker("live-provider", vehicle)
export const userLocationIcon = marker("user-location", user, 24)
export const requestIcon = marker("request", iconMarkup("warning", 19), 34)

// Same hues as the service artwork, darkened for contrast on a white map chip.
const directoryGlyphs: Record<ServiceKey, { ink: string; glyph: string }> = {
  tow: {
    ink: "#087470",
    glyph: mapGlyph('<path d="M3 15h12V6.5l-7.5 4.2M15 11h2.5l3.5 3.5v3H3v-3.5m13-5.5h2.5v2M7.5 10.7v2"/><circle cx="7" cy="18" r="2" fill="white"/><circle cx="17.5" cy="18" r="2" fill="white"/>'),
  },
  battery: {
    ink: "#234DB2",
    glyph: mapGlyph('<rect x="3.5" y="7" width="17" height="12" rx="2"/><path d="M7 7V5m10 2V5m-3.5 4.5-3.5 4h4l-3.5 3.5"/>'),
  },
  wheel: {
    ink: "#7F470E",
    glyph: mapGlyph('<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4"/><path d="M12 8v1.3m-4 3h1.3m2.7 2.4V16m2.7-4H16"/>'),
  },
  fuel: {
    ink: "#71349D",
    glyph: mapGlyph('<path d="M9 6V4.5h7L20 9v9a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V9l4-3Zm2 0h4.2l3 3H11V6Zm-1 6 5 5m0-5-5 5"/>'),
  },
  lockout: {
    ink: "#952363",
    glyph: mapGlyph('<path d="M13 13.2a5.5 5.5 0 1 0-2.3-2.3l-6.2 6.2V20h3v-2.5h2.5v-2.6l2.9-1.7Z"/><circle cx="16" cy="8" r="1" fill="currentColor" stroke="none"/>'),
  },
  mechanic: {
    ink: "#166940",
    glyph: mapGlyph('<path d="M13.5 10.5a5.4 5.4 0 0 0 6.6-6.1l-3.4 3.4-2.4-2.4 3.4-3.4a5.4 5.4 0 0 0-6.2 6.6l-7 7a2.6 2.6 0 0 0 3.7 3.7l5.3-5.3"/>'),
  },
}

const directoryIconCache = new Map<ServiceKey, L.DivIcon>()

export function directoryProviderIcon(item: ProviderAvailability): L.DivIcon {
  const specialty = getDirectoryPrimarySpecialty(item)
  const cached = directoryIconCache.get(specialty)
  if (cached) return cached
  const { glyph, ink } = directoryGlyphs[specialty]
  const icon = marker("directory", glyph, 30, ink)
  directoryIconCache.set(specialty, icon)
  return icon
}

export function directoryClusterIcon(count: number): L.DivIcon {
  const label = count > 99 ? "99+" : String(Math.max(2, Math.round(count)))
  return marker("directory-cluster", `<span class="pomich-map-marker__count">${label}</span>`, count > 99 ? 44 : 40)
}
