export interface TelegramWebAppUser {
  id?: number
  first_name?: string
  last_name?: string
  username?: string
  language_code?: string
}

export interface TelegramThemeParams {
  bg_color?: string
  text_color?: string
  hint_color?: string
  link_color?: string
  button_color?: string
  button_text_color?: string
  secondary_bg_color?: string
  header_bg_color?: string
  accent_text_color?: string
  section_bg_color?: string
  section_header_text_color?: string
  subtitle_text_color?: string
  destructive_text_color?: string
}

export interface TelegramMainButton {
  text: string
  color: string
  textColor: string
  isVisible: boolean
  isActive: boolean
  isProgressVisible: boolean
  setText: (text: string) => void
  onClick: (callback: () => void) => void
  offClick: (callback: () => void) => void
  show: () => void
  hide: () => void
  enable: () => void
  disable: () => void
  showProgress: (leaveActive?: boolean) => void
  hideProgress: () => void
  setParams: (params: { text?: string; color?: string; text_color?: string; is_active?: boolean; is_visible?: boolean }) => void
}

export interface TelegramBackButton {
  isVisible: boolean
  onClick: (callback: () => void) => void
  offClick: (callback: () => void) => void
  show: () => void
  hide: () => void
}

export interface TelegramHapticFeedback {
  impactOccurred: (style: "light" | "medium" | "heavy" | "rigid" | "soft") => void
  notificationOccurred: (type: "error" | "success" | "warning") => void
  selectionChanged: () => void
}

export interface TelegramSafeAreaInset {
  top?: number
  bottom?: number
  left?: number
  right?: number
}

export interface TelegramContact {
  phone_number?: string
  first_name?: string
  last_name?: string
  user_id?: number
}

export interface TelegramLocationManager {
  isInited?: boolean
  isLocationAvailable?: boolean
  isAccessRequested?: boolean
  isAccessGranted?: boolean
  init?: (callback?: () => void) => void
  getLocation?: (callback: (location: TelegramLocationCoords | null) => void) => void
  openSettings?: () => void
}

export interface TelegramLocationCoords {
  latitude: number
  longitude: number
  altitude?: number
  course?: number
  speed?: number
  horizontal_accuracy?: number
  vertical_accuracy?: number
  course_accuracy?: number
  speed_accuracy?: number
}

export interface TelegramWebApp {
  openTelegramLink?: (url: string) => void
  initData?: string
  initDataUnsafe?: {
    user?: TelegramWebAppUser
    start_param?: string
  }
  version?: string
  platform?: string
  colorScheme?: "light" | "dark"
  themeParams?: TelegramThemeParams
  isExpanded?: boolean
  /** Bot API 8.0+ — Mini App is covering the full screen under Telegram chrome. */
  isFullscreen?: boolean
  viewportHeight?: number
  viewportStableHeight?: number
  /** Bot API 7.0+ — system safe area (notch / home indicator). */
  safeAreaInset?: TelegramSafeAreaInset
  /** Bot API 8.0+ — content safe area inside Telegram chrome. */
  contentSafeAreaInset?: TelegramSafeAreaInset
  headerColor?: string
  backgroundColor?: string
  isClosingConfirmationEnabled?: boolean
  MainButton?: TelegramMainButton
  BackButton?: TelegramBackButton
  HapticFeedback?: TelegramHapticFeedback
  /** Bot API 8.0+ — native location permission + GPS. */
  LocationManager?: TelegramLocationManager
  ready?: () => void
  expand?: () => void
  close?: () => void
  requestFullscreen?: () => void
  exitFullscreen?: () => void
  isVersionAtLeast?: (version: string) => boolean
  setHeaderColor?: (color: string) => void
  setBackgroundColor?: (color: string) => void
  enableClosingConfirmation?: () => void
  disableClosingConfirmation?: () => void
  isVerticalSwipesEnabled?: boolean
  enableVerticalSwipes?: () => void
  disableVerticalSwipes?: () => void
  /** Bot API 6.9+ — native share-phone popup. */
  requestContact?: (callback: (shared: boolean) => void) => void
  onEvent?: (eventType: string, eventHandler: (...args: unknown[]) => void) => void
  offEvent?: (eventType: string, eventHandler: (...args: unknown[]) => void) => void
}

/** True when WebApp reports Bot API >= required (no-op / false if helper missing). */
export function telegramSupportsVersion(webApp: TelegramWebApp | undefined, version: string): boolean {
  return Boolean(webApp?.isVersionAtLeast?.(version))
}

export interface TelegramContext {
  isTelegram: boolean
  initData?: string
  user?: TelegramWebAppUser
  chatId?: string
  botKind?: "customer" | "provider"
  webApp?: TelegramWebApp
}

declare global {
  interface Window {
    __pomichTelegramReady?: Promise<void>
    Telegram?: {
      WebApp?: TelegramWebApp
    }
  }
}

export function getTelegramContext(): TelegramContext {
  if (typeof window === "undefined") {
    return { isTelegram: false }
  }

  const webApp = window.Telegram?.WebApp
  const user = webApp?.initDataUnsafe?.user
  const chatId = user?.id ? String(user.id) : undefined

  return {
    isTelegram: Boolean(webApp?.initData),
    initData: webApp?.initData,
    user,
    chatId,
    botKind: resolveTelegramBotKind() ?? undefined,
    webApp,
  }
}

/** Resolve which Telegram bot opened the Mini App (hint only; backend verifies signature). */
export function resolveTelegramBotKind(): "customer" | "provider" | null {
  if (typeof window === "undefined") return null

  const queryBot = new URLSearchParams(window.location.search).get("tgBot")?.trim().toLowerCase()
  if (queryBot === "customer" || queryBot === "client") return "customer"
  if (queryBot === "provider" || queryBot === "partner") return "provider"

  const startParam = window.Telegram?.WebApp?.initDataUnsafe?.start_param?.trim().toLowerCase()
  if (startParam === "customer" || startParam === "client") return "customer"
  if (startParam === "provider" || startParam === "partner") return "provider"

  const queryRole = new URLSearchParams(window.location.search).get("role")?.trim().toLowerCase()
  if (queryRole === "customer" || queryRole === "provider") return queryRole

  return null
}

/** Map Telegram start_param or URL ?role= / ?tgBot= to onboarding role (customer|provider). */
export function resolveEntryRole(): "customer" | "provider" | null {
  if (typeof window === "undefined") return null

  const botKind = resolveTelegramBotKind()
  if (botKind) return botKind

  const queryRole = new URLSearchParams(window.location.search).get("role")
  if (queryRole === "customer" || queryRole === "provider") return queryRole

  const startParam = window.Telegram?.WebApp?.initDataUnsafe?.start_param?.trim().toLowerCase()
  if (!startParam) return null
  if (startParam === "customer" || startParam === "client") return "customer"
  if (startParam === "provider" || startParam === "partner") return "provider"
  return null
}

/** Mini App deep-link screens from bot WebApp buttons (?screen= / start_param). */
export type PomichEntryScreen =
  | "order"
  | "profile"
  | "history"
  | "cabinet"
  | "duty"
  | "offers"
  | "verify"
  | "orders"

const ENTRY_SCREEN_ALIASES: Record<string, PomichEntryScreen> = {
  order: "order",
  help: "order",
  call: "order",
  profile: "profile",
  cabinet: "cabinet",
  dashboard: "cabinet",
  history: "history",
  duty: "duty",
  online: "duty",
  go_online: "duty",
  offers: "offers",
  verify: "verify",
  verification: "verify",
  orders: "orders",
}

/** Read the screen named on the Telegram inline button (not just role/home). */
export function resolveEntryScreen(): PomichEntryScreen | null {
  if (typeof window === "undefined") return null

  const queryScreen = new URLSearchParams(window.location.search).get("screen")?.trim().toLowerCase()
  if (queryScreen && ENTRY_SCREEN_ALIASES[queryScreen]) {
    return ENTRY_SCREEN_ALIASES[queryScreen]
  }

  const startParam = window.Telegram?.WebApp?.initDataUnsafe?.start_param?.trim().toLowerCase()
  if (!startParam) return null
  // start_param may be "duty", "partner_duty", "customer_history", etc.
  const parts = startParam.split(/[_\-:]+/).filter(Boolean)
  for (const part of [startParam, ...parts].reverse()) {
    if (ENTRY_SCREEN_ALIASES[part]) return ENTRY_SCREEN_ALIASES[part]
  }
  return null
}

/** Clear consumed screen param so refresh does not re-open a one-shot deep link forever. */
export function clearEntryScreenParam() {
  if (typeof window === "undefined") return
  const url = new URL(window.location.href)
  if (!url.searchParams.has("screen")) return
  url.searchParams.delete("screen")
  window.history.replaceState(window.history.state ?? {}, "", `${url.pathname}${url.search}${url.hash}`)
}

const PUBLIC_EPHEMERAL_QUERY_KEYS = [
  "service",
  "role",
  "screen",
  "tgBot",
  "providerToken",
  "adminToken",
  "providerId",
  "logged_out",
] as const

/**
 * Keep the address bar as https://pomich.help/ after deep links are consumed.
 * Customer/partner role lives in React state + session storage — not in the URL.
 * Hidden admin entry may keep `?role=admin` when preserveAdminRole is true.
 */
export function sanitizePublicAppUrl(options?: { preserveAdminRole?: boolean }) {
  if (typeof window === "undefined") return
  const url = new URL(window.location.href)
  const preserveAdmin =
    options?.preserveAdminRole !== false && url.searchParams.get("role") === "admin"
  let changed = false
  for (const key of PUBLIC_EPHEMERAL_QUERY_KEYS) {
    if (key === "role" && preserveAdmin) continue
    if (!url.searchParams.has(key)) continue
    url.searchParams.delete(key)
    changed = true
  }
  if (url.hash && url.hash !== "#admin") {
    url.hash = ""
    changed = true
  }
  if (!changed) return
  window.history.replaceState(window.history.state ?? {}, "", `${url.pathname}${url.search}${url.hash}` || "/")
}

const THEME_PARAM_MAP: Record<string, string> = {
  bg_color: "--tg-theme-bg-color",
  text_color: "--tg-theme-text-color",
  hint_color: "--tg-theme-hint-color",
  link_color: "--tg-theme-link-color",
  button_color: "--tg-theme-button-color",
  button_text_color: "--tg-theme-button-text-color",
  secondary_bg_color: "--tg-theme-secondary-bg-color",
  header_bg_color: "--tg-theme-header-bg-color",
  accent_text_color: "--tg-theme-accent-text-color",
  section_bg_color: "--tg-theme-section-bg-color",
  section_header_text_color: "--tg-theme-section-header-text-color",
  subtitle_text_color: "--tg-theme-subtitle-text-color",
  destructive_text_color: "--tg-theme-destructive-text-color",
}

const DEFAULT_THEME: Record<string, string> = {
  "--tg-theme-bg-color": "#F6F7F8",
  "--tg-theme-text-color": "#111315",
  "--tg-theme-hint-color": "#6B7280",
  "--tg-theme-link-color": "#2F80ED",
  "--tg-theme-button-color": "#16A36A",
  "--tg-theme-button-text-color": "#FFFFFF",
  "--tg-theme-secondary-bg-color": "#FFFFFF",
  "--tg-theme-header-bg-color": "#FFFFFF",
  "--tg-theme-accent-text-color": "#16A36A",
  "--tg-theme-section-bg-color": "#FFFFFF",
  "--tg-theme-section-header-text-color": "#111315",
  "--tg-theme-subtitle-text-color": "#6B7280",
  "--tg-theme-destructive-text-color": "#EF4444",
}

function setInsetCssVar(root: HTMLElement, name: string, value: number | undefined) {
  if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
    root.style.setProperty(name, `${value}px`)
  }
}

/**
 * Keep app shell height aligned with the *visible* viewport (Telegram WebApp
 * stable height, or browser visualViewport). Prevents bottom-sheet clipping
 * under mobile browser chrome / Telegram UI.
 */
export function syncAppViewportHeight(webApp?: TelegramWebApp) {
  if (typeof document === "undefined" || typeof window === "undefined") return

  const root = document.documentElement
  const tgStableHeight = webApp?.viewportStableHeight
  const visualHeight = window.visualViewport?.height
  const innerHeight = window.innerHeight

  /* Check if virtual keyboard is likely open (visual viewport shrunk or focused input) */
  const activeElement = document.activeElement
  const isInputFocused =
    Boolean(activeElement) &&
    (activeElement?.tagName === "INPUT" ||
      activeElement?.tagName === "TEXTAREA" ||
      (activeElement as HTMLElement)?.isContentEditable)
  const isKeyboardOpen =
    isInputFocused || (typeof visualHeight === "number" && visualHeight > 0 && visualHeight < innerHeight * 0.82)

  let stableHeight: number
  if (typeof tgStableHeight === "number" && Number.isFinite(tgStableHeight) && tgStableHeight > 0) {
    stableHeight = tgStableHeight
  } else if (isKeyboardOpen) {
    /* Keep existing stable height or fallback to innerHeight when typing */
    const existing = parseFloat(root.style.getPropertyValue("--tg-viewport-stable-height"))
    stableHeight = Number.isFinite(existing) && existing > 0 ? existing : innerHeight
  } else {
    const candidates = [visualHeight, innerHeight].filter(
      (value): value is number => typeof value === "number" && Number.isFinite(value) && value > 0,
    )
    stableHeight = candidates.length > 0 ? Math.round(Math.min(...candidates)) : innerHeight
  }

  root.style.setProperty("--tg-viewport-stable-height", `${stableHeight}px`)

  if (typeof visualHeight === "number" && Number.isFinite(visualHeight) && visualHeight > 0) {
    root.style.setProperty("--tg-viewport-visible-height", `${Math.round(visualHeight)}px`)
  }

  const safe = webApp?.safeAreaInset
  setInsetCssVar(root, "--tg-safe-area-inset-top", safe?.top)
  setInsetCssVar(root, "--tg-safe-area-inset-right", safe?.right)
  setInsetCssVar(root, "--tg-safe-area-inset-bottom", safe?.bottom)
  setInsetCssVar(root, "--tg-safe-area-inset-left", safe?.left)

  const content = webApp?.contentSafeAreaInset
  /* Fullscreen without a reported content inset still needs room under Close/⋯ */
  const contentTop =
    typeof content?.top === "number" && content.top > 0
      ? content.top
      : webApp?.isFullscreen
        ? 48
        : content?.top
  setInsetCssVar(root, "--tg-content-safe-area-inset-top", contentTop)
  setInsetCssVar(root, "--tg-content-safe-area-inset-right", content?.right)
  setInsetCssVar(root, "--tg-content-safe-area-inset-bottom", content?.bottom)
  setInsetCssVar(root, "--tg-content-safe-area-inset-left", content?.left)
}

export function applyTelegramTheme(webApp?: TelegramWebApp) {
  if (typeof document === "undefined") return

  const root = document.documentElement
  const params = webApp?.themeParams ?? {}
  const usesPomichTheme = Boolean(root.dataset.pomichTheme)

  if (usesPomichTheme) {
    for (const cssVar of Object.values(THEME_PARAM_MAP)) {
      root.style.removeProperty(cssVar)
    }
  } else {
    for (const [key, cssVar] of Object.entries(THEME_PARAM_MAP)) {
      const value = params[key as keyof TelegramThemeParams]
      if (value) root.style.setProperty(cssVar, value)
    }

    for (const [cssVar, fallback] of Object.entries(DEFAULT_THEME)) {
      if (!root.style.getPropertyValue(cssVar)) root.style.setProperty(cssVar, fallback)
    }
  }

  syncAppViewportHeight(webApp)

  if (usesPomichTheme) {
    return
  }

  // setHeaderColor / setBackgroundColor: Bot API 6.1+
  if (!telegramSupportsVersion(webApp, "6.1")) return

  const headerColor = params.header_bg_color ?? params.bg_color
  const backgroundColor = params.bg_color
  if (headerColor) webApp?.setHeaderColor?.(headerColor)
  if (backgroundColor) webApp?.setBackgroundColor?.(backgroundColor)
}

/** Allow finger scroll inside the Mini App (Bot API 7.7+). */
export function enableTelegramPageScroll(webApp?: TelegramWebApp) {
  if (!telegramSupportsVersion(webApp, "7.7")) return
  webApp?.disableVerticalSwipes?.()
}

export function initTelegramApp(): TelegramContext {
  const ctx = getTelegramContext()
  if (ctx.isTelegram && ctx.webApp) {
    ctx.webApp.ready?.()
    ctx.webApp.expand?.()
    enableTelegramPageScroll(ctx.webApp)
    applyTelegramTheme(ctx.webApp)
  }
  return ctx
}

export function telegramHaptic(
  webApp?: TelegramWebApp,
  kind: "light" | "medium" | "heavy" | "selection" | "success" | "error" | "warning" = "light",
) {
  const haptic = webApp?.HapticFeedback
  if (!haptic) return
  if (kind === "selection") {
    haptic.selectionChanged?.()
    return
  }
  if (kind === "success" || kind === "error" || kind === "warning") {
    haptic.notificationOccurred?.(kind)
    return
  }
  haptic.impactOccurred?.(kind)
}

interface TelegramContactRequestedEvent {
  responseUnsafe?: {
    contact?: TelegramContact
  }
  contact?: TelegramContact
}

/** One-tap phone share via Telegram native dialog (Bot API 6.9+). */
export function requestTelegramContact(webApp?: TelegramWebApp): Promise<TelegramContact | null> {
  if (typeof window === "undefined" || !webApp?.requestContact || !telegramSupportsVersion(webApp, "6.9")) {
    return Promise.resolve(null)
  }

  return new Promise((resolve) => {
    let settled = false
    const finish = (contact: TelegramContact | null) => {
      if (settled) return
      settled = true
      webApp.offEvent?.("contactRequested", onContactRequested)
      resolve(contact)
    }

    const onContactRequested = (payload: unknown) => {
      const event = payload as TelegramContactRequestedEvent
      const contact = event?.responseUnsafe?.contact ?? event?.contact
      finish(contact?.phone_number ? contact : null)
    }

    webApp.onEvent?.("contactRequested", onContactRequested)
    webApp.requestContact?.((shared) => {
      if (!shared) finish(null)
    })

    window.setTimeout(() => finish(null), 120_000)
  })
}

/** Open Telegram's native location permission settings (Bot API 8.0+). */
export function openTelegramLocationSettings(webApp?: TelegramWebApp): boolean {
  const manager = webApp?.LocationManager ?? (typeof window !== "undefined" ? window.Telegram?.WebApp?.LocationManager : undefined)
  if (!manager || typeof manager.openSettings !== "function") return false
  try {
    manager.openSettings()
    return true
  } catch {
    return false
  }
}

/**
 * Ask Telegram LocationManager for a fix (Bot API 8.0+).
 * Returns false when the API is unavailable so the caller can fall back to browser geolocation.
 * Only runs inside a real Telegram Mini App session (non-empty initData) — never on the public website.
 */
export function requestTelegramLocation(
  onSuccess: (point: { lat: number; lng: number }) => void,
  onDenied: () => void,
  onUnavailable: () => void,
  webApp?: TelegramWebApp,
): boolean {
  const resolved =
    webApp ?? (typeof window !== "undefined" ? window.Telegram?.WebApp : undefined)
  const initData = String(resolved?.initData || "").trim()
  if (!initData) return false

  const manager = resolved?.LocationManager
  if (!manager || typeof manager.getLocation !== "function") return false

  let settled = false
  let hangGuard: number | undefined
  const settle = (fn: () => void) => {
    if (settled) return
    settled = true
    if (typeof hangGuard === "number") window.clearTimeout(hangGuard)
    fn()
  }

  const readLocation = () => {
    try {
      manager.getLocation?.((location) => {
        if (
          location &&
          Number.isFinite(location.latitude) &&
          Number.isFinite(location.longitude)
        ) {
          settle(() => onSuccess({ lat: location.latitude, lng: location.longitude }))
          return
        }
        if (manager.isAccessRequested && manager.isAccessGranted === false) {
          settle(() => onDenied())
          return
        }
        settle(() => onUnavailable())
      })
    } catch {
      settle(() => onUnavailable())
    }
  }

  try {
    // If init/getLocation hangs (stub / broken bridge), fall through to browser GPS.
    hangGuard = window.setTimeout(() => settle(() => onUnavailable()), 8_000)
    if (!manager.isInited && typeof manager.init === "function") {
      manager.init(() => readLocation())
    } else {
      readLocation()
    }
    return true
  } catch {
    if (typeof hangGuard === "number") window.clearTimeout(hangGuard)
    return false
  }
}
