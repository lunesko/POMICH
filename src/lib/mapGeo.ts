import type { LatLngTuple, Map as LeafletMap } from "leaflet"

import { requestTelegramLocation } from "../telegram"

export type GeoPoint = { lat: number; lng: number }

/** True inside a real Telegram Mini App session (non-empty initData). */
export function isTelegramMiniApp(): boolean {
  return Boolean(typeof window !== "undefined" && String(window.Telegram?.WebApp?.initData || "").trim())
}

export type SheetSnapForPadding = "collapsed" | "half" | "expanded"

/** Minimum movement before the map recenters on passive geo updates (address / city sync). */
export const MAP_RECENTER_THRESHOLD_M = 40

/** Follow-camera / live marker: small moves still update like a navigator. */
export const MAP_LIVE_FOLLOW_THRESHOLD_M = 5

/** Debounce window for reverse-geocode / heavier geo side effects. */
export const MAP_GEO_DEBOUNCE_MS = 400

/** Short debounce for live watchPosition → marker/camera (navigator feel). */
export const MAP_GEO_WATCH_DEBOUNCE_MS = 120

/** Distances below this use instant panBy; larger moves use a single flyTo. */
export const MAP_FLY_THRESHOLD_M = 200

/** Follow-camera zoom by ground speed (navigation-style). */
export const MAP_ZOOM_STATIONARY = 17
export const MAP_ZOOM_SLOW = 16
export const MAP_ZOOM_CITY = 15
export const MAP_ZOOM_FAST = 14

/** m/s — below this ≈ standing / parking crawl (covers phone GPS jitter ~≤10 km/h). */
export const MAP_SPEED_STATIONARY_MPS = 2.8
/** m/s — slow city crawl, lights, approach to turn (~16 km/h). */
export const MAP_SPEED_SLOW_MPS = 4.5
/** m/s — typical city traffic ceiling (~50 km/h). */
export const MAP_SPEED_CITY_MPS = 13.9

/** Ignore zoom flicker smaller than this many zoom levels. */
export const MAP_ZOOM_HYSTERESIS = 0.55

/** Default sheet heights (% of ride-screen) when CSS vars / DOM measurement are unavailable. */
export const DEFAULT_SHEET_HEIGHTS_VH = {
  peek: 28,
  half: 54,
  expanded: 74,
} as const

/** Extra clearance above the sheet edge so the marker sits in the visible map center. */
export const SHEET_PADDING_SAFETY_PX = 52

/** Persist last GPS across Telegram WebApp reopen (sessionStorage is wiped). */
export const GEO_POSITION_STORAGE_KEY = "pomichLastGeoPosition"
export const GEO_PERMISSION_STORAGE_KEY = "pomichGeoPermission"

/** Prefer cached coords up to 24h so reopen does not force a new OS prompt. */
export const GEO_CACHE_MAX_AGE_MS = 24 * 60 * 60 * 1000

/** Browser may return a cached fix without re-prompting when within this age. */
export const GEO_BROWSER_MAX_AGE_AUTO_MS = 15 * 60 * 1000

const EARTH_RADIUS_M = 6371000
// A city-level IP/Wi-Fi estimate must not be presented as a roadside pickup pin.
const MAP_MAX_PICKUP_ACCURACY_M = 250
const GEO_IMPRECISE_MESSAGE =
  "Браузер визначив лише неточне місцезнаходження. Оберіть точку на карті вручну."

function isMapGeoPoint(point: GeoPoint): boolean {
  // Leaflet/Web Mercator cannot display the poles; do not silently clamp a GPS fix.
  return Number.isFinite(point.lat) && Math.abs(point.lat) <= 85.05112878 &&
    Number.isFinite(point.lng) && Math.abs(point.lng) <= 180
}

function usableBrowserGeoPoint(position: GeolocationPosition): GeoPoint | null {
  const { latitude, longitude, accuracy } = position.coords
  const point = { lat: latitude, lng: longitude }
  return isMapGeoPoint(point) && Number.isFinite(accuracy) && accuracy >= 0 &&
    accuracy <= MAP_MAX_PICKUP_ACCURACY_M ? point : null
}

const SHEET_SELECTOR =
  ".pomich-ride-screen--overlay .pomich-sheet-panel--bottom, .pomich-ride-screen .pomich-sheet-panel--bottom"

export type RememberedGeoPermission = "granted" | "denied"

export type GeoRequestMode = "auto" | "explicit"

export function distanceMeters(from: GeoPoint, to: GeoPoint): number {
  const toRadians = (value: number) => (value * Math.PI) / 180
  const deltaLat = toRadians(to.lat - from.lat)
  const deltaLng = toRadians(to.lng - from.lng)
  const lat1 = toRadians(from.lat)
  const lat2 = toRadians(to.lat)

  const a =
    Math.sin(deltaLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(deltaLng / 2) ** 2

  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a))
  return EARTH_RADIUS_M * c
}

export function shouldRecenterMap(from: GeoPoint, to: GeoPoint, thresholdM = MAP_RECENTER_THRESHOLD_M): boolean {
  return distanceMeters(from, to) >= thresholdM
}

/**
 * Ignore watchPosition jitter inside the reported accuracy circle. A real move is
 * accepted quickly, while a stationary phone no longer reloads map/API data every
 * time the OS nudges the coordinates by a few metres.
 */
export function shouldAcceptGeoUpdate(
  from: GeoPoint,
  to: GeoPoint,
  accuracyM?: number | null,
): boolean {
  if (!isMapGeoPoint(to) || (typeof accuracyM === "number" &&
    (!Number.isFinite(accuracyM) || accuracyM < 0 || accuracyM > MAP_MAX_PICKUP_ACCURACY_M))) return false
  const accuracy =
    typeof accuracyM === "number" && Number.isFinite(accuracyM) && accuracyM > 0
      ? accuracyM
      : 0
  const thresholdM = Math.max(MAP_LIVE_FOLLOW_THRESHOLD_M, Math.min(accuracy * 0.35, 50))
  return distanceMeters(from, to) >= thresholdM
}

/**
 * Map zoom for navigation follow:
 * - standing → close-in
 * - slow (lights / before a turn) → detail
 * - city speed → mid
 * - fast → pull back
 * Returns null when speed is unknown — caller keeps the current zoom.
 */
export function resolveMapZoomForSpeed(speedMps: number | null | undefined): number | null {
  if (typeof speedMps !== "number" || !Number.isFinite(speedMps) || speedMps < 0) return null
  if (speedMps < MAP_SPEED_STATIONARY_MPS) return MAP_ZOOM_STATIONARY
  if (speedMps < MAP_SPEED_SLOW_MPS) return MAP_ZOOM_SLOW
  if (speedMps < MAP_SPEED_CITY_MPS) return MAP_ZOOM_CITY
  return MAP_ZOOM_FAST
}

/** Keep current zoom unless the speed-based target moved enough (reduces flicker). */
export function resolveFollowZoom(
  speedMps: number | null | undefined,
  currentZoom: number,
  hysteresis = MAP_ZOOM_HYSTERESIS,
): number {
  const target = resolveMapZoomForSpeed(speedMps)
  if (target == null) {
    return Number.isFinite(currentZoom) ? currentZoom : MAP_ZOOM_CITY
  }
  if (!Number.isFinite(currentZoom)) return target
  if (Math.abs(currentZoom - target) < hysteresis) return currentZoom
  return target
}

/** Format ground speed for the map HUD (Google/Waze style km/h). */
export function formatSpeedKmh(speedMps: number | null | undefined): string {
  // null/undefined = no live GPS speed yet — do not fake a stationary "0".
  if (typeof speedMps !== "number" || !Number.isFinite(speedMps) || speedMps < 0) return "—"
  // Floor GPS jitter when parked / crawling so the dial does not flash ~5–10 km/h.
  const grounded = speedMps < MAP_SPEED_STATIONARY_MPS ? 0 : speedMps
  const kmh = Math.round(grounded * 3.6)
  return String(Math.max(0, kmh))
}

export function resolveGroundSpeedMps(
  position: {
    coords: { speed: number | null; latitude: number; longitude: number }
    timestamp?: number
  },
  previous?: { point: GeoPoint; at: number } | null,
): number | null {
  const reported = position.coords.speed
  if (typeof reported === "number" && Number.isFinite(reported) && reported >= 0) {
    return reported
  }
  if (!previous) return null
  const at =
    typeof position.timestamp === "number" && Number.isFinite(position.timestamp)
      ? position.timestamp
      : Date.now()
  const dtSec = (at - previous.at) / 1000
  if (!(dtSec > 0.35) || dtSec > 45) return null
  const meters = distanceMeters(previous.point, {
    lat: position.coords.latitude,
    lng: position.coords.longitude,
  })
  return Math.max(0, meters / dtSec)
}

/** Exponential moving average to calm GPS speed noise. */
export function smoothSpeedMps(
  previous: number | null | undefined,
  next: number | null | undefined,
  alpha = 0.35,
): number | null {
  if (typeof next !== "number" || !Number.isFinite(next) || next < 0) {
    return typeof previous === "number" && Number.isFinite(previous) ? previous : null
  }
  if (typeof previous !== "number" || !Number.isFinite(previous)) return next
  return previous * (1 - alpha) + next * alpha
}

export function readCachedGeoPosition(maxAgeMs = GEO_CACHE_MAX_AGE_MS): GeoPoint | null {
  if (typeof window === "undefined") return null
  try {
    const raw = window.localStorage.getItem(GEO_POSITION_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as { lat?: number; lng?: number; at?: number }
    const lat = Number(parsed.lat)
    const lng = Number(parsed.lng)
    const at = Number(parsed.at)
    if (!isMapGeoPoint({ lat, lng })) return null
    // Missing/invalid `at` is treated as expired so corrupt entries cannot stick forever.
    if (!Number.isFinite(at) || (maxAgeMs > 0 && Date.now() - at > maxAgeMs)) return null
    return { lat, lng }
  } catch {
    return null
  }
}

export function writeCachedGeoPosition(point: GeoPoint): void {
  if (typeof window === "undefined") return
  if (!isMapGeoPoint(point)) return
  try {
    window.localStorage.setItem(
      GEO_POSITION_STORAGE_KEY,
      JSON.stringify({ lat: point.lat, lng: point.lng, at: Date.now() }),
    )
  } catch {
    // ignore quota / private mode
  }
}

export function readRememberedGeoPermission(): RememberedGeoPermission | null {
  if (typeof window === "undefined") return null
  try {
    const value = window.localStorage.getItem(GEO_PERMISSION_STORAGE_KEY)
    if (value === "granted" || value === "denied") return value
  } catch {
    // ignore
  }
  return null
}

export function writeRememberedGeoPermission(status: RememberedGeoPermission): void {
  if (typeof window === "undefined") return
  try {
    window.localStorage.setItem(GEO_PERMISSION_STORAGE_KEY, status)
  } catch {
    // ignore
  }
}

/** Query Permissions API when available (often missing inside Telegram WebViews). */
export async function resolveGeoPermission(): Promise<"granted" | "denied" | "prompt" | "unknown"> {
  const remembered = readRememberedGeoPermission()
  if (typeof navigator === "undefined" || !navigator.permissions?.query) {
    return remembered ?? "unknown"
  }
  try {
    const result = await navigator.permissions.query({ name: "geolocation" as PermissionName })
    if (result.state === "granted" || result.state === "denied") {
      writeRememberedGeoPermission(result.state)
      return result.state
    }
    if (result.state === "prompt") {
      // Telegram/Safari often report "prompt" even after a successful fix in-session.
      // Prefer sticky grant so watchPosition / speed zoom can start without re-prompting.
      if (remembered === "granted") return "granted"
      return "prompt"
    }
  } catch {
    // Telegram / Safari may reject geolocation permission queries.
  }
  return remembered ?? "unknown"
}

/**
 * True when we can call getCurrentPosition without expecting a fresh OS prompt.
 */
export async function canRequestGeoSilently(): Promise<boolean> {
  const state = await resolveGeoPermission()
  return state === "granted"
}

/** Read the live bottom-sheet height in px (most accurate for Telegram overlay). */
export function measureBottomSheetHeightPx(): number {
  if (typeof document === "undefined") return 0
  const sheet = document.querySelector(SHEET_SELECTOR) as HTMLElement | null
  if (!sheet) return 0
  const height = sheet.getBoundingClientRect().height
  return Number.isFinite(height) && height > 0 ? height : 0
}

/**
 * Bottom padding (px) so locate/flyTo places the user in the visible map above the sheet.
 * Prefers live DOM sheet height; falls back to snap × map height. Always pads when a sheet
 * is present — including collapsed peek — so the point never sits under the panel.
 */
export function resolveSheetBottomPaddingPx(
  sheetSnap: SheetSnapForPadding | undefined,
  mapHeightPx: number,
  heightsVh: { peek: number; half: number; expanded: number } = DEFAULT_SHEET_HEIGHTS_VH,
  options: { overlayMode?: boolean; measuredSheetPx?: number } = {},
): number {
  if (mapHeightPx <= 0) return 0

  const measured =
    typeof options.measuredSheetPx === "number" && options.measuredSheetPx > 0
      ? options.measuredSheetPx
      : measureBottomSheetHeightPx()

  if (measured > 0) {
    return Math.min(measured + SHEET_PADDING_SAFETY_PX, mapHeightPx * 0.9)
  }

  if (!sheetSnap && !options.overlayMode) return 0

  const snap: SheetSnapForPadding = sheetSnap ?? "half"
  const vh =
    snap === "expanded" ? heightsVh.expanded : snap === "collapsed" ? heightsVh.peek : heightsVh.half

  return Math.min((vh / 100) * mapHeightPx + SHEET_PADDING_SAFETY_PX, mapHeightPx * 0.9)
}

/**
 * Shift fly/pan target south so `point` lands in the vertical center of the unobscured viewport
 * (map height minus bottom sheet), not the geometric center of the full map container.
 */
export function offsetLatLngForBottomPadding(
  map: LeafletMap,
  point: LatLngTuple,
  paddingBottomPx: number,
  zoom: number,
): LatLngTuple {
  if (paddingBottomPx <= 0) return point
  const projected = map.project(point, zoom)
  // Leaflet Y grows downward: push target south so the real point sits higher on screen.
  const shifted = map.unproject([projected.x, projected.y + paddingBottomPx / 2], zoom)
  return [shifted.lat, shifted.lng]
}

export function moveMapToPoint(
  map: LeafletMap,
  point: LatLngTuple,
  {
    animateLarge = true,
    minZoom = 14,
    targetZoom,
    paddingBottom = 0,
  }: {
    animateLarge?: boolean
    minZoom?: number
    /** Absolute follow zoom (speed-based). When set, replaces the minZoom floor. */
    targetZoom?: number
    /** Pixels covered by bottom sheet — target is offset so the point stays above it. */
    paddingBottom?: number
  } = {},
): void {
  const currentZoom = map.getZoom()
  const zoom =
    typeof targetZoom === "number" && Number.isFinite(targetZoom)
      ? targetZoom
      : Math.max(currentZoom, minZoom)
  const target = offsetLatLngForBottomPadding(map, point, paddingBottom, zoom)
  const zoomDelta = Math.abs(currentZoom - zoom)

  if (animateLarge || zoomDelta >= 0.35) {
    map.flyTo(target, zoom, { duration: zoomDelta >= 0.35 ? 0.5 : 0.55 })
    return
  }

  const mapCenter = map.getCenter()
  const meters = distanceMeters({ lat: mapCenter.lat, lng: mapCenter.lng }, { lat: target[0], lng: target[1] })

  if (meters >= MAP_FLY_THRESHOLD_M) {
    map.flyTo(target, zoom, { duration: 0.55 })
    return
  }

  const projectedTarget = map.project(target, zoom)
  const current = map.project(mapCenter, zoom)
  map.panBy([projectedTarget.x - current.x, projectedTarget.y - current.y], { animate: false })
}

/** Shared geolocation options with a low-accuracy fallback for Telegram WebApp. */
export type GeoRequestErrorKind = "permission-denied" | "unavailable"

export function classifyGeolocationError(error: GeolocationPositionError): {
  kind: GeoRequestErrorKind
  message: string
} {
  if (error.code === error.PERMISSION_DENIED) {
    return {
      kind: "permission-denied",
      message: "Дозвольте доступ до геолокації в браузері або Telegram, потім натисніть кнопку ще раз.",
    }
  }
  if (error.code === error.TIMEOUT) {
    return {
      kind: "unavailable",
      message: "Не вдалося визначити місцезнаходження вчасно. Натисніть «Оновити» або оберіть точку на карті.",
    }
  }
  return {
    kind: "unavailable",
    message: "Не вдалося визначити місцезнаходження. Спробуйте ще раз або оберіть точку на карті.",
  }
}

function finishGeoSuccess(
  point: GeoPoint,
  onSuccess: (point: GeoPoint) => void,
  options: { rememberGrant?: boolean } = {},
): void {
  writeCachedGeoPosition(point)
  // Only sticky-grant after a real browser Geolocation fix — Telegram LocationManager /
  // bot session coords are not the same as OS browser permission (Safari/Chrome watch).
  if (options.rememberGrant !== false) {
    writeRememberedGeoPermission("granted")
  }
  onSuccess(point)
}

/**
 * Request device location.
 * - `auto`: single low-accuracy call with long maximumAge; reuses localStorage cache so
 *   Telegram WebApp reopen does not re-prompt. Never calls browser getCurrentPosition
 *   unless Permissions API / sticky memory says granted — Mini App alone is not enough.
 * - `explicit`: user gesture — may try high accuracy then fall back once (not after deny).
 */
export function requestCurrentPosition(
  onSuccess: (point: GeoPoint) => void,
  onError: (message: string, kind?: GeoRequestErrorKind) => void,
  options: { mode?: GeoRequestMode; requireFresh?: boolean } = {},
): void {
  const mode: GeoRequestMode = options.mode ?? "explicit"
  if (typeof navigator === "undefined" || !("geolocation" in navigator)) {
    onError("Геолокація недоступна у цьому браузері.", "unavailable")
    return
  }

  const acceptAutoPosition = (position: GeolocationPosition, current?: GeoPoint | null) => {
    const point = usableBrowserGeoPoint(position)
    if (point) finishGeoSuccess(point, onSuccess)
    else if (!current) onError(GEO_IMPRECISE_MESSAGE, "unavailable")
  }

  if (mode === "auto") {
    const remembered = readRememberedGeoPermission()
    const cached = readCachedGeoPosition()

    // Stale local "denied" must not permanently block if the OS already re-allowed.
    if (remembered === "denied") {
      void resolveGeoPermission().then((state) => {
        if (state === "granted") {
          navigator.geolocation.getCurrentPosition(
            (position) => {
              if (cached && !usableBrowserGeoPoint(position)) onSuccess(cached)
              else acceptAutoPosition(position)
            },
            (error) => {
              const classified = classifyGeolocationError(error)
              if (classified.kind === "permission-denied") writeRememberedGeoPermission("denied")
              if (cached) onSuccess(cached)
              else onError(classified.message, classified.kind)
            },
            { enableHighAccuracy: false, timeout: 12000, maximumAge: GEO_BROWSER_MAX_AGE_AUTO_MS },
          )
          return
        }
        if (state === "prompt") {
          // Clear sticky deny so a later explicit tap can prompt cleanly.
          try {
            window.localStorage.removeItem(GEO_PERMISSION_STORAGE_KEY)
          } catch {
            // ignore
          }
        }
        if (cached) onSuccess(cached)
        else {
          onError(
            "Доступ до геолокації заборонено. Увімкніть його в налаштуваннях Telegram / браузера, потім натисніть «Оновити».",
            "permission-denied",
          )
        }
      })
      return
    }

    if (cached) {
      // Restore immediately — avoid getCurrentPosition unless permission is known-granted.
      onSuccess(cached)
      void resolveGeoPermission().then((state) => {
        if (state !== "granted") return
        navigator.geolocation.getCurrentPosition(
          (position) => acceptAutoPosition(position, cached),
          () => undefined,
          { enableHighAccuracy: false, timeout: 8000, maximumAge: GEO_BROWSER_MAX_AGE_AUTO_MS },
        )
      })
      return
    }

    // No cache: never call browser getCurrentPosition unless permission is already
    // granted — even inside Telegram Mini App. Auto getCurrentPosition / watchPosition
    // on every WebApp open was spamming the OS "Allow geolocation?" dialog.
    // Prefer Telegram LocationManager only when access is already granted there;
    // otherwise leave UI idle for an explicit «Оновити» tap.
    void resolveGeoPermission().then((state) => {
      if (state === "granted") {
        navigator.geolocation.getCurrentPosition(
          (position) => acceptAutoPosition(position),
          (error) => {
            const classified = classifyGeolocationError(error)
            if (classified.kind === "permission-denied") writeRememberedGeoPermission("denied")
            onError(classified.message, classified.kind)
          },
          { enableHighAccuracy: false, timeout: 15000, maximumAge: GEO_BROWSER_MAX_AGE_AUTO_MS },
        )
        return
      }
      if (state === "denied") {
        writeRememberedGeoPermission("denied")
        onError(
          "Доступ до геолокації заборонено. Увімкніть його в налаштуваннях браузера, потім натисніть «Оновити».",
          "permission-denied",
        )
        return
      }

      if (isTelegramMiniApp()) {
        const manager = window.Telegram?.WebApp?.LocationManager
        const telegramAlreadyGranted = Boolean(manager?.isAccessGranted)
        if (telegramAlreadyGranted) {
          const started = requestTelegramLocation(
            (point) => finishGeoSuccess(point, onSuccess, { rememberGrant: false }),
            () =>
              onError(
                "Повторіть визначення місця, щоб дозволити геолокацію в Telegram.",
                "unavailable",
              ),
            () =>
              onError(
                "Повторіть визначення місця, щоб дозволити геолокацію в Telegram.",
                "unavailable",
              ),
          )
          if (started) return
        }
      }

      onError(
        "Повторіть визначення місця, щоб дозволити геолокацію в браузері.",
        "unavailable",
      )
    })
    return
  }

  // Explicit user gesture: start browser GPS immediately (same tap stack — required by
  // Safari/Chrome), and race Telegram LocationManager when available. First success wins.
  // One source failing must not abort the other until both have finished.
  try {
    window.localStorage.removeItem(GEO_PERMISSION_STORAGE_KEY)
  } catch {
    // ignore
  }

  let settled = false
  let raceReady = false
  let browserDone = false
  let telegramDone = false
  let browserFailure: { message: string; kind?: GeoRequestErrorKind } | null = null
  let telegramStarted = false

  const settleSuccess = (point: GeoPoint, rememberGrant: boolean) => {
    if (settled) {
      // Race already took Telegram/LM — still sticky-grant when browser later succeeds.
      if (rememberGrant) writeRememberedGeoPermission("granted")
      return
    }
    settled = true
    finishGeoSuccess(point, onSuccess, { rememberGrant })
  }
  const trySettleError = () => {
    if (settled || !raceReady) return
    if (!browserDone) return
    if (telegramStarted && !telegramDone) return
    settled = true
    const failure = browserFailure
    if (failure) {
      // Sticky deny only when the whole race fails — LM-only success must not leave
      // pomichGeoPermission=denied (that kills watchPosition / speed HUD).
      if (failure.kind === "permission-denied") {
        writeRememberedGeoPermission("denied")
      }
      onError(failure.message, failure.kind)
      return
    }
    onError(
      "Не вдалося визначити місцезнаходження. Спробуйте ще раз або оберіть точку на карті.",
      "unavailable",
    )
  }
  const markBrowserDone = (failure?: { message: string; kind?: GeoRequestErrorKind }) => {
    browserDone = true
    if (failure) browserFailure = failure
    trySettleError()
  }
  const markTelegramDone = () => {
    telegramDone = true
    trySettleError()
  }

  const requestBrowserExplicit = () => {
    // Public browsers should ask for an accurate fix first. Telegram WebViews are
    // more reliable when the permission prompt starts with a low-power request;
    // Telegram LocationManager races it and can still return the precise fix.
    const telegramWebView = isTelegramMiniApp()
    const firstOptions: PositionOptions = telegramWebView
      ? { enableHighAccuracy: false, timeout: 8000, maximumAge: 15_000 }
      : { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
    const fallbackOptions: PositionOptions = telegramWebView
      ? { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 }
      : { enableHighAccuracy: false, timeout: 8000, maximumAge: 0 }

    const failBrowser = (error: GeolocationPositionError, canRestoreCache: boolean) => {
      const failure = classifyGeolocationError(error)
      if (failure.kind !== "permission-denied" && canRestoreCache && telegramWebView && !options.requireFresh) {
        const cached = readCachedGeoPosition()
        if (cached) {
          settleSuccess(cached, false)
          markBrowserDone()
          return
        }
      }
      markBrowserDone(failure)
    }

    const retryBrowser = (afterCoarseFix: boolean) => {
      navigator.geolocation.getCurrentPosition(
        (position) => {
          const point = usableBrowserGeoPoint(position)
          if (!point) {
            markBrowserDone({ message: GEO_IMPRECISE_MESSAGE, kind: "unavailable" })
            return
          }
          settleSuccess(point, true)
          markBrowserDone()
        },
        (error) => {
          if (afterCoarseFix && error.code !== error.PERMISSION_DENIED) {
            markBrowserDone({ message: GEO_IMPRECISE_MESSAGE, kind: "unavailable" })
            return
          }
          failBrowser(error, !afterCoarseFix)
        },
        afterCoarseFix ? { enableHighAccuracy: true, timeout: 8000, maximumAge: 0 } : fallbackOptions,
      )
    }

    navigator.geolocation.getCurrentPosition(
      (position) => {
        const point = usableBrowserGeoPoint(position)
        if (!point) {
          retryBrowser(true)
          return
        }
        settleSuccess(point, true)
        markBrowserDone()
      },
      (error) => {
        if (error.code === error.PERMISSION_DENIED) failBrowser(error, false)
        else retryBrowser(false)
      },
      firstOptions,
    )
  }

  // Always kick browser GPS in this gesture first (public site + TG WebView).
  requestBrowserExplicit()

  // Optionally race Telegram LocationManager; do not treat LM as browser grant.
  telegramStarted = requestTelegramLocation(
    (point) => {
      settleSuccess(point, false)
      markTelegramDone()
    },
    () => markTelegramDone(),
    () => markTelegramDone(),
  )
  if (!telegramStarted) {
    telegramDone = true
  }
  raceReady = true
  trySettleError()
}
