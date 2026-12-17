import { SecondaryButton } from "../ui/SecondaryButton"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import "./CustomerFlowUx.css"
import { ApiRequestError, cancelOrder as cancelOrderRequest, confirmOrderPrice, createOrder, getCustomerOrders, getMapProviders, getOrder, getTelegramSession, messageFromFetchError, retryDispatch, submitOrderReview, updateCustomerProfile, type AuthSession, type CustomerProfile, type OrderResponse, type ProviderAvailability } from "../../api/client"
import OrderSupport from "./OrderSupport"
import useApproachOrder from "../../hooks/useApproachOrder"
import { RideScreen, RideScreenFooterContext } from "../layout/RideScreen"
import { calculatePrice, isWithinUkraineServiceArea, ON_SITE_DESTINATION_LABEL, sanitizeLocation, serviceRequiresDestination, validateCustomerOrderInput, type CustomerOrderInput, type ServiceKey } from "../../lib/pomichDomain"
import { getTelegramContext, openTelegramLocationSettings } from "../../telegram"
import { isCustomerProfileComplete, isCustomerReadyForOrder, mergeCustomerProfiles } from "../../lib/customerProfile"
import { PICKUP, services, type Point, type OrderStatus, type Screen, type GeoState } from "../../lib/constants"
import { createServiceDetails, serviceDetailsComplete, summarizeServiceDetails, type ServiceDetails } from "../../lib/serviceDetails"
import { authSessionStorageKey, isExplicitLogout, purgeStaleCustomerSessions, readPersistedCustomerId, readStoredAuthSession, storeAuthSession } from "../../lib/auth"
import { clearActiveOrder, enrichProfileWithTelegram, isActiveOrderStatus, isTerminalOrderStatus, persistActiveOrder, pickLatestActiveOrder, readActiveOrder, readBootstrapProfileForCustomer, resolveCustomerAuthSession } from "../../lib/customerSession"
import { reverseGeocodeAddress } from "../../lib/reverseGeocode"
import { MAP_GEO_DEBOUNCE_MS, MAP_GEO_WATCH_DEBOUNCE_MS, MAP_RECENTER_THRESHOLD_M, canRequestGeoSilently, isTelegramMiniApp, readCachedGeoPosition, readRememberedGeoPermission, requestCurrentPosition, resolveGroundSpeedMps, shouldAcceptGeoUpdate, shouldRecenterMap, smoothSpeedMps, writeCachedGeoPosition, writeRememberedGeoPermission } from "../../lib/mapGeo"
import { syncProfileCityFromGeo } from "../../lib/syncProfileCityFromGeo"
import { OrderErrorStep, OrderFinalStep } from "./OrderTerminalStep"
import { useTelegramMainButton, useTelegramBackButton, useTelegramUx } from "../../hooks/useTelegramUx"
import { normalizeOrderStatus, screenForOrderStatus } from "../../lib/orderStatus"
import { OtpVerificationPanel } from "../ui/OtpVerificationPanel"
import { validateUkraineMobilePhone } from "../../lib/ukrainePhone"
import { useConfirmDialog } from "../ui/ConfirmDialog"
import { normalizeServiceCity, nearestServiceCity, resolveServiceCityFromGeo } from "../../lib/ukraineCities"
import { resolveDisplayedServiceCity, writeCityUserPicked, writePreferredCity } from "../../lib/preferredCity"
import { subscribeOrderEvents } from "../../lib/realtime"
import { resolveServiceDestination, resolveOrderDistanceKm, StepBack, SheetHeading, CustomerTrustPanel } from "./CustomerFlowUi"

import HomeStep from "./HomeStep"
import LocationStep from "./LocationStep"
import DestinationStep from "./DestinationStep"
import DetailsStep from "./DetailsStep"
import ReviewStep from "./ReviewStep"
import SearchingStep from "./SearchingStep"
import AcceptedStep from "./AcceptedStep"
import AssignedStep from "./AssignedStep"
import TrackingStep from "./TrackingStep"
import ArrivedStep from "./ArrivedStep"
import InProgressStep from "./InProgressStep"

export default function CustomerFlow({
  onLogout,
  initialService,
  onInitialServiceConsumed,
  onExistingPhone,
}: {
  onLogout?: () => void
  initialService?: ServiceKey
  onExistingPhone?: (phone: string, service: ServiceKey) => void
  onInitialServiceConsumed?: () => void
} = {}) {
  const confirm = useConfirmDialog()
  const telegramContext = useMemo(() => getTelegramContext(), [])
  const initialCustomerId = useMemo(() => readPersistedCustomerId(telegramContext.chatId), [telegramContext.chatId])
  const [customerId, setCustomerId] = useState(initialCustomerId)
  const [customerAccessToken, setCustomerAccessToken] = useState<string | undefined>(() => readStoredAuthSession(authSessionStorageKey("customer", initialCustomerId), "customer", initialCustomerId))
  const customerAuthToken = customerAccessToken
  const savedDraft = useMemo(() => {
    try {
      const value = JSON.parse(window.sessionStorage.getItem(`pomichDraft:${initialCustomerId}`) || "null")
      if (value && Date.now() - value.savedAt < 12 * 60 * 60 * 1000 && ["home", "location", "destination", "details", "review"].includes(value.screen) && ["tow", "battery", "wheel", "fuel", "lockout", "mechanic"].includes(value.selectedService)) return value
    } catch { /* Invalid or old drafts are ignored. */ }
    return undefined
  }, [initialCustomerId])
  const restoredActiveOrder = useMemo(() => readActiveOrder(), [])
  // An active order or a form already in progress is more important than a
  // shortcut from the catalog. A home-only save contains no in-progress form.
  const landingEntry = initialService && !restoredActiveOrder && (!savedDraft || savedDraft.screen === "home")
    ? initialService
    : undefined
  const restoredDraft = landingEntry ? undefined : savedDraft
  useEffect(() => {
    if (initialService) onInitialServiceConsumed?.()
  }, [initialService, onInitialServiceConsumed])
  const [screen, setScreen] = useState<Screen>(() => {
    const restoredStatus = restoredActiveOrder?.status
    if (!restoredStatus) return landingEntry ? "location" : restoredDraft?.screen || "home"
    const normalized = normalizeOrderStatus(restoredStatus)
    return normalized === "draft" ? "home" : screenForOrderStatus(normalized)
  })
  const [selectedService, setSelectedService] = useState<ServiceKey>(landingEntry ?? restoredDraft?.selectedService ?? "tow")
  const [destination, setDestination] = useState<string>(restoredDraft?.destination || "")
  const [destinationCandidate, setDestinationCandidate] = useState(Boolean(restoredDraft?.destinationCandidate))
  const [destinationResolved, setDestinationResolved] = useState(Boolean(restoredDraft?.destinationResolved))
  const [serviceDetails, setServiceDetails] = useState<ServiceDetails>(() => restoredDraft?.serviceDetails || createServiceDetails(selectedService))
  const [customerComment, setCustomerComment] = useState<string>(restoredDraft?.customerComment || "")
  const [loading, setLoading] = useState(false)
  const [priceConfirming, setPriceConfirming] = useState(false)
  const [priceConfirmError, setPriceConfirmError] = useState<string | undefined>()
  const [cancelling, setCancelling] = useState(false)
  const [cancelError, setCancelError] = useState<string | undefined>()
  const [orderId, setOrderId] = useState<string | undefined>(() => restoredActiveOrder?.orderId)
  const [currentOrder, setCurrentOrder] = useState<OrderResponse | undefined>()
  const [syncError, setSyncError] = useState(false)
  const [lastOrderSync, setLastOrderSync] = useState<number>()
  const { displayOrder, fresh: providerFresh, delayed: approachDelayed, now: reliabilityNow } = useApproachOrder(currentOrder)
  const [status, setStatus] = useState<OrderStatus>(() => {
    const restoredStatus = restoredActiveOrder?.status
    return restoredStatus ? normalizeOrderStatus(restoredStatus) : "draft"
  })
  const [geoState, setGeoState] = useState<GeoState>(() => {
    if (restoredDraft?.manualPickup && restoredDraft.pickup) return "success"
    if (typeof window === "undefined") return "requesting"
    if (readCachedGeoPosition()) return "unavailable"
    if (readRememberedGeoPermission() === "denied") return "permission-denied"
    // No sticky grant and no cache — wait for «Оновити»; do not auto-prompt the OS.
    if (readRememberedGeoPermission() === "granted") return "requesting"
    return "unavailable"
  })
  const [geoMessage, setGeoMessage] = useState(() => {
    if (restoredDraft?.manualPickup && restoredDraft.pickup) return "Місце подачі обрано на карті."
    if (typeof window === "undefined") return "Визначаємо ваше місцезнаходження…"
    if (readCachedGeoPosition()) return "Місцезнаходження з попереднього сеансу."
    if (readRememberedGeoPermission() === "denied") {
      return "Доступ до геолокації заборонено. Дозвольте геолокацію у налаштуваннях браузера; або виберіть точку вручну на карті."
    }
    if (readRememberedGeoPermission() === "granted") {
      return "Визначаємо ваше місцезнаходження…"
    }
    return "Натисніть «Оновити», щоб дозволити геолокацію."
  })
  const [addressLabel, setAddressLabel] = useState<string>(restoredDraft?.addressLabel || "Визначаємо адресу…")
  const [geoRecenterTrigger, setGeoRecenterTrigger] = useState(0)
  const [geoSpeedMps, setGeoSpeedMps] = useState<number | null>(null)
  const [pickup, setPickup] = useState<Point>(() => restoredDraft?.pickup || readCachedGeoPosition() || PICKUP)
  const manualPickupRef = useRef(Boolean(restoredDraft?.manualPickup))
  const explicitGeoRecenterRef = useRef(false)
  const skipNextAutoGeoRef = useRef(false)
  /** True while an explicit «Оновити» request is in flight — blocks StrictMode auto re-entry. */
  const explicitGeoInFlightRef = useRef(false)
  /** Bumped on each geo request so stale auto callbacks cannot overwrite «Оновити». */
  const geoRequestGenRef = useRef(0)
  const pickupRef = useRef<Point>(readCachedGeoPosition() ?? PICKUP)
  const geoWatchDebounceRef = useRef<number | undefined>(undefined)
  const geoMotionSampleRef = useRef<{ point: Point; at: number } | null>(null)
  const geoSpeedSmoothRef = useRef<number | null>(null)
  const lastGeocodedPickupRef = useRef<Point | null>(null)
  const lastCitySyncPickupRef = useRef<Point | null>(null)
  const [destinationPoint, setDestinationPoint] = useState<Point>(restoredDraft?.destinationPoint || PICKUP)
  const [liveNearbyProviders, setLiveNearbyProviders] = useState<ProviderAvailability[]>([])
  const [liveNearbyLoading, setLiveNearbyLoading] = useState(false)
  const [customerReviewSaving, setCustomerReviewSaving] = useState(false)
  const [customerReviewError, setCustomerReviewError] = useState<string | undefined>()
  const [customerReviewSubmitted, setCustomerReviewSubmitted] = useState(false)
  const [customerProfile, setCustomerProfile] = useState<CustomerProfile>(() => {
    const token = readStoredAuthSession(authSessionStorageKey("customer", initialCustomerId), "customer", initialCustomerId)
    const bootstrap = token || telegramContext.initData ? readBootstrapProfileForCustomer(initialCustomerId) : undefined
    if (bootstrap) {
      return enrichProfileWithTelegram(bootstrap, telegramContext, initialCustomerId)
    }
    return enrichProfileWithTelegram(undefined, telegramContext, initialCustomerId)
  })
  const [customerVerificationSaving, setCustomerVerificationSaving] = useState(false)
  const [registeredPhone, setRegisteredPhone] = useState<string>()
  const [customerVerificationError, setCustomerVerificationError] = useState<string | undefined>()
  const userInitiatedCancelRef = useRef(false)

  useEffect(() => {
    const key = `pomichDraft:${customerId}`
    if (!["home", "location", "destination", "details", "review"].includes(screen)) { window.sessionStorage.removeItem(key); return }
    try {
      window.sessionStorage.setItem(key, JSON.stringify({ savedAt: Date.now(), screen, selectedService, destination, destinationCandidate, destinationResolved, serviceDetails, customerComment, pickup, destinationPoint, addressLabel, manualPickup: manualPickupRef.current }))
    } catch { /* Storage may be disabled; the live form still works. */ }
  }, [customerId, screen, selectedService, destination, destinationCandidate, destinationResolved, serviceDetails, customerComment, pickup, destinationPoint, addressLabel])

  const serviceCity = useMemo(
    () =>
      resolveDisplayedServiceCity({
        profileCity: customerProfile.city,
        pickup,
      }),
    [customerProfile.city, pickup.lat, pickup.lng],
  )

  // A 0.001° cell is roughly 75–111 m in Ukraine/central Europe. Nearby providers
  // use a 35 km radius, so re-querying for every 2–10 m GPS wobble adds traffic but
  // cannot materially change the result.
  const nearbyQueryLat = Math.round(pickup.lat * 1000) / 1000
  const nearbyQueryLng = Math.round(pickup.lng * 1000) / 1000

  const applyServiceCity = useCallback(
    (nextCity: string) => {
      const normalized = normalizeServiceCity(nextCity)
      writePreferredCity(normalized)
      writeCityUserPicked(true)
      if (normalized === serviceCity) return
      setCustomerProfile((profile) => ({ ...profile, city: normalized }))
      /* Keep real GPS pickup — only change the service-city preference. */
      setGeoMessage(`Місто сервісу: ${normalized}`)
      if (customerId && customerAuthToken) {
        updateCustomerProfile(customerId, { city: normalized }, customerAuthToken).catch(() => undefined)
      }
    },
    [serviceCity, customerId, customerAuthToken],
  )

  useEffect(() => {
    if (screen !== "home") return
    let cancelled = false
    setLiveNearbyLoading(true)
    getMapProviders({
      lat: nearbyQueryLat,
      lng: nearbyQueryLng,
      radiusKm: 35,
      kind: "dispatch",
      status: "online",
      verificationStatus: "verified",
    })
      .then((items) => {
        if (cancelled) return
        setLiveNearbyProviders(Array.isArray(items) ? items : [])
      })
      .catch(() => {
        if (!cancelled) setLiveNearbyProviders([])
      })
      .finally(() => {
        if (!cancelled) setLiveNearbyLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [screen, nearbyQueryLat, nearbyQueryLng])

  const orderInput: CustomerOrderInput = {
    service: selectedService,
    customerLocation: addressLabel,
    destination,
    distanceKm: resolveOrderDistanceKm(selectedService, pickup, destinationPoint),
  }

  const applyCustomerSession = (session: AuthSession) => {
    const nextCustomerId = session.customerId ?? session.subjectId
    if (!nextCustomerId || !session.accessToken) return
    setCustomerId(nextCustomerId)
    setCustomerAccessToken(session.accessToken)
    storeAuthSession(authSessionStorageKey("customer", nextCustomerId), session)
    if (typeof window !== "undefined") window.sessionStorage.setItem("pomichCustomerId", nextCustomerId)
    if (session.profile) setCustomerProfile((profile) => mergeCustomerProfiles(profile, { ...session.profile!, id: nextCustomerId }))
  }

  const ensureCustomerSession = async () => {
    if (telegramContext.initData) {
      const resolved = await resolveCustomerAuthSession(telegramContext)
      setCustomerId(resolved.customerId)
      setCustomerAccessToken(resolved.token)
      if (resolved.profile) setCustomerProfile(resolved.profile)
      return { customerId: resolved.customerId, token: resolved.token }
    }
    const resolved = await resolveCustomerAuthSession(telegramContext)
    setCustomerId(resolved.customerId)
    setCustomerAccessToken(resolved.token)
    if (resolved.profile) setCustomerProfile(resolved.profile)
    return { customerId: resolved.customerId, token: resolved.token }
  }

  useEffect(() => {
    purgeStaleCustomerSessions(initialCustomerId)
  }, [initialCustomerId])

  useEffect(() => {
    telegramContext.webApp?.ready?.()
    telegramContext.webApp?.expand?.()
  }, [telegramContext.webApp])

  useEffect(() => {
    if (!telegramContext.initData || isExplicitLogout(telegramContext.chatId)) return
    let cancelled = false

    resolveCustomerAuthSession(telegramContext)
      .then((resolved) => {
        if (cancelled) return
        setCustomerId(resolved.customerId)
        setCustomerAccessToken(resolved.token)
        if (resolved.profile) {
          setCustomerProfile((current) => {
            const merged = mergeCustomerProfiles(current, resolved.profile!)
            if (
              current.id === merged.id &&
              current.name === merged.name &&
              current.phone === merged.phone &&
              current.city === merged.city &&
              current.verificationStatus === merged.verificationStatus
            ) {
              return current
            }
            return merged
          })
        }
      })
      .catch(() => undefined)

    return () => {
      cancelled = true
    }
  }, [telegramContext.initData, telegramContext.chatId, telegramContext.user?.first_name, telegramContext.user?.last_name, telegramContext.user?.username])

  useEffect(() => {
    if (!telegramContext.chatId || !telegramContext.initData) return

    getTelegramSession(telegramContext.chatId, telegramContext.initData, telegramContext.botKind)
      .then((session) => {
        if (session.customerId) setCustomerId(session.customerId)
        if (session.profile) {
          setCustomerProfile((profile) => {
            const merged = mergeCustomerProfiles(profile, { ...session.profile!, id: session.customerId ?? profile.id })
            if (
              profile.id === merged.id &&
              profile.name === merged.name &&
              profile.phone === merged.phone &&
              profile.city === merged.city &&
              profile.verificationStatus === merged.verificationStatus
            ) {
              return profile
            }
            return merged
          })
        }
        if (!session.location || manualPickupRef.current || readActiveOrder()) return
        const point = { lat: session.location.latitude, lng: session.location.longitude }
        writeCachedGeoPosition(point)
        // Session coords are not an OS browser geolocation grant — do not sticky-grant
        // or Safari/Chrome watchPosition may fail silently while HUD stuck at "0"/"—".
        setPickup(point)
        setGeoState("telegram")
        setGeoMessage("Геолокацію отримано з Telegram.")
      })
      .catch(() => {
        setGeoMessage("Не вдалося синхронізувати геолокацію з Telegram.")
      })
  }, [telegramContext.chatId, telegramContext.initData])

  useEffect(() => {
    pickupRef.current = pickup
  }, [pickup])

  useEffect(() => {
    if (screen === "cancelled" || screen === "completed") return

    const previous = lastGeocodedPickupRef.current
    if (previous && !shouldRecenterMap(previous, pickup, MAP_RECENTER_THRESHOLD_M)) return

    let cancelled = false
    const timeoutId = window.setTimeout(() => {
      reverseGeocodeAddress(pickup).then((label) => {
        if (cancelled) return
        lastGeocodedPickupRef.current = pickup
        const looksLikeCoords = /^\s*-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?\s*$/.test(label)
        if (looksLikeCoords) {
          const nearest = nearestServiceCity(pickup)
          setAddressLabel(nearest ? `${label} · біля ${nearest.city}` : label)
          return
        }
        setAddressLabel(label)
      })
    }, MAP_GEO_DEBOUNCE_MS)

    return () => {
      cancelled = true
      window.clearTimeout(timeoutId)
    }
  }, [pickup, screen])

  useEffect(() => {
    if (screen === "cancelled" || screen === "completed") return
    if (geoState !== "success" && geoState !== "telegram") return

    const previous = lastCitySyncPickupRef.current
    if (previous && !shouldRecenterMap(previous, pickup, MAP_RECENTER_THRESHOLD_M)) return

    let cancelled = false
    lastCitySyncPickupRef.current = pickup
    syncProfileCityFromGeo(pickup, customerId, customerAuthToken, customerProfile.city)
      .then((result) => {
        if (cancelled || !result) return
        if (typeof window !== "undefined") {
          writePreferredCity(result.city)
        }
        setCustomerProfile((profile) => {
          const targetCity = result.saved?.city || result.city
          const resolvedTarget = resolveServiceCityFromGeo(pickup, targetCity) || result.city
          if (
            profile.city === resolvedTarget &&
            (!result.saved || profile.verificationStatus === result.saved.verificationStatus)
          ) {
            return profile
          }
          const next = result.saved
            ? mergeCustomerProfiles(profile, { ...result.saved, city: resolvedTarget })
            : { ...profile, city: resolvedTarget }
          if (typeof window !== "undefined") {
            window.sessionStorage.setItem("pomichBootstrapProfile", JSON.stringify(next))
          }
          return next
        })
      })
      .catch(() => undefined)

    return () => {
      cancelled = true
    }
  }, [pickup, geoState, customerId, customerAuthToken, customerProfile.city, screen])

  useEffect(() => {
    if (screen === "cancelled" || screen === "completed") return
    if (geoState === "telegram") return
    if (geoState !== "requesting") return
    if (explicitGeoInFlightRef.current) return
    if (skipNextAutoGeoRef.current) {
      skipNextAutoGeoRef.current = false
      return
    }

    let cancelled = false
    const requestGen = geoRequestGenRef.current
    requestCurrentPosition(
      (nextPoint) => {
        if (cancelled || manualPickupRef.current || requestGen !== geoRequestGenRef.current) return
        setPickup(nextPoint)
        setGeoState("success")
        setGeoMessage("Місцезнаходження визначено.")
        if (explicitGeoRecenterRef.current) {
          explicitGeoRecenterRef.current = false
          setGeoRecenterTrigger((value) => value + 1)
        }
      },
      (message, kind) => {
        if (cancelled || manualPickupRef.current || requestGen !== geoRequestGenRef.current) return
        setGeoState(kind === "permission-denied" ? "permission-denied" : "unavailable")
        setGeoMessage(message)
      },
      { mode: "auto" },
    )

    return () => {
      cancelled = true
    }
  }, [geoState, screen])

  // Reopen with cached coords: quiet refresh only when OS permission is already granted.
  useEffect(() => {
    if (geoState !== "success" || manualPickupRef.current) return
    let cancelled = false
    const requestGen = geoRequestGenRef.current
    void canRequestGeoSilently().then((ok) => {
      if (cancelled || !ok) return
      requestCurrentPosition(
        (nextPoint) => {
          if (cancelled || manualPickupRef.current || requestGen !== geoRequestGenRef.current) return
          setPickup(nextPoint)
        },
        () => undefined,
        { mode: "auto" },
      )
    })
    return () => {
      cancelled = true
    }
    // Intentionally once when we first become successful (incl. cache restore).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const mapScreens: Screen[] = ["home", "location", "destination"]
    if (!mapScreens.includes(screen)) return
    // Live watch after browser success, or Telegram Mini App session pin (WebView GPS).
    // Deny in Mini App must not sticky-wipe the session pin.
    if (geoState !== "success" && !(geoState === "telegram" && isTelegramMiniApp())) return
    if (typeof navigator === "undefined" || !("geolocation" in navigator)) return
    if (typeof navigator.geolocation.watchPosition !== "function") return

    let cancelled = false
    let watchId: number | undefined
    let denied = false

    const applyGeoPosition = (position: GeolocationPosition) => {
      if (manualPickupRef.current) return
      const nextPoint = { lat: position.coords.latitude, lng: position.coords.longitude }
      const rawSpeed = resolveGroundSpeedMps(position, geoMotionSampleRef.current)
      const smoothed = smoothSpeedMps(geoSpeedSmoothRef.current, rawSpeed)
      geoSpeedSmoothRef.current = smoothed
      setGeoSpeedMps(smoothed)
      geoMotionSampleRef.current = {
        point: nextPoint,
        at: typeof position.timestamp === "number" ? position.timestamp : Date.now(),
      }
      if (!shouldAcceptGeoUpdate(pickupRef.current, nextPoint, position.coords.accuracy)) return
      writeCachedGeoPosition(nextPoint)
      // Navigator-style updates, with only sub-accuracy stationary jitter filtered above.
      pickupRef.current = nextPoint
      setPickup(nextPoint)
      if (isTelegramMiniApp()) writeRememberedGeoPermission("granted")
      setGeoState((current) => (current === "telegram" ? "success" : current))
    }

    const startWatch = () => {
      if (cancelled || denied || typeof watchId === "number") return
      watchId = navigator.geolocation.watchPosition(
        (position) => {
          if (denied) return
          window.clearTimeout(geoWatchDebounceRef.current)
          geoWatchDebounceRef.current = window.setTimeout(() => {
            applyGeoPosition(position)
          }, MAP_GEO_WATCH_DEBOUNCE_MS)
        },
        (error) => {
          if (error.code === error.PERMISSION_DENIED) {
            denied = true
            setGeoSpeedMps(null)
            geoSpeedSmoothRef.current = null
            if (typeof watchId === "number") {
              navigator.geolocation.clearWatch(watchId)
              watchId = undefined
            }
            // Telegram Mini App: LM/session pin must survive a WebView geolocation deny.
            if (!isTelegramMiniApp() && !manualPickupRef.current) {
              writeRememberedGeoPermission("denied")
              setGeoState("permission-denied")
              setGeoMessage(
                "Дозвольте доступ до геолокації в браузері або Telegram, потім натисніть «Оновити».",
              )
            }
            return
          }
          // Transient timeout / unavailable — keep last point; clear speed so HUD shows "—".
          setGeoSpeedMps(null)
          geoSpeedSmoothRef.current = null
        },
        { enableHighAccuracy: true, maximumAge: 1000, timeout: 15000 },
      )
    }

    // watchPosition also triggers the OS geolocation prompt — never start it
    // just because we are inside Telegram Mini App without a silent browser grant.
    void canRequestGeoSilently().then((ok) => {
      if (cancelled || !ok) return
      startWatch()
    })

    return () => {
      cancelled = true
      window.clearTimeout(geoWatchDebounceRef.current)
      if (typeof watchId === "number") navigator.geolocation.clearWatch(watchId)
      setGeoSpeedMps(null)
      geoSpeedSmoothRef.current = null
      geoMotionSampleRef.current = null
    }
  }, [screen, geoState])

  const retryGeolocation = () => {
    manualPickupRef.current = false
    explicitGeoRecenterRef.current = true
    skipNextAutoGeoRef.current = true
    explicitGeoInFlightRef.current = true
    geoRequestGenRef.current += 1
    const requestGen = geoRequestGenRef.current
    /* Keep intentional city pick — locate only refreshes GPS/address. */
    setGeoState("requesting")
    setGeoMessage("Визначаємо ваше місцезнаходження…")
    setAddressLabel("Визначаємо адресу…")
    // Safety: never leave the button stuck on «Оновлюємо…» if the OS never answers.
    window.setTimeout(() => {
      if (requestGen !== geoRequestGenRef.current) return
      if (!explicitGeoInFlightRef.current) return
      explicitGeoInFlightRef.current = false
      setGeoState((current) => (current === "requesting" ? "unavailable" : current))
      setGeoMessage("Не вдалося визначити місцезнаходження вчасно. Натисніть «Оновити» ще раз або оберіть точку на карті.")
    }, 20_000)
    // Call from the click gesture so iOS Safari / Telegram can show the permission prompt.
    requestCurrentPosition(
      (nextPoint) => {
        if (requestGen !== geoRequestGenRef.current) return
        explicitGeoInFlightRef.current = false
        setPickup(nextPoint)
        setGeoState("success")
        setGeoMessage("Місцезнаходження визначено.")
        if (explicitGeoRecenterRef.current) {
          explicitGeoRecenterRef.current = false
          setGeoRecenterTrigger((value) => value + 1)
        }
      },
      (message, kind) => {
        if (requestGen !== geoRequestGenRef.current) return
        explicitGeoInFlightRef.current = false
        setGeoState(kind === "permission-denied" ? "permission-denied" : "unavailable")
        setGeoMessage(message)
      },
      { mode: "explicit" },
    )
  }

  const openGeoSettings = () => {
    const opened = openTelegramLocationSettings(telegramContext.webApp)
    if (!opened) {
      setGeoMessage(
        "Увімкніть геолокацію в налаштуваннях телефону / браузера для pomich.help, потім натисніть «Оновити».",
      )
      setGeoState("permission-denied")
    }
  }

  const geoLoading = geoState === "requesting"
  const geoError = geoState === "permission-denied"
    ? (geoMessage || "Дозвольте доступ до геолокації в браузері або Telegram, потім натисніть «Оновити».")
    : geoState === "unavailable"
      ? (geoMessage || "Не вдалося визначити геолокацію. Натисніть «Оновити» або оберіть точку на карті.")
      : undefined

  const discardUnavailableOrder = (error: unknown) => {
    const code = (error as { status?: number })?.status
    if (code !== 403 && code !== 404) return false
    clearActiveOrder()
    setOrderId(undefined)
    setCurrentOrder(undefined)
    setStatus("draft")
    setSyncError(false)
    setScreen("home")
    return true
  }

  /* Transport errors retain the active order; only a server snapshot can end it. */
  useEffect(() => {
    let cancelled = false
    let restoring = false
    let restored = false
    const restore = async () => {
      if (cancelled || restoring || restored) return
      restoring = true
      try {
        const session = await ensureCustomerSession()
        if (cancelled || !session.customerId || !session.token) return
        const stored = readActiveOrder()
        let full: OrderResponse | undefined
        let findActive = !stored?.orderId
        if (stored?.orderId) {
          try { full = await getOrder(stored.orderId, session.token) }
          catch (error) {
            if (cancelled) return
            if (!discardUnavailableOrder(error)) throw error
            findActive = true
          }
          if (full && isTerminalOrderStatus(normalizeOrderStatus(full.status))) findActive = true
        }
        if (findActive) {
          const orders = await getCustomerOrders(session.customerId, session.token, 20)
          const active = pickLatestActiveOrder(orders)
          full = (active ? orders.find(item => item.id === active.orderId) : undefined) || full
        }
        if (cancelled) return
        restored = true
        setSyncError(false)
        if (!full?.id) return
        const nextStatus = normalizeOrderStatus(full.status)
        setOrderId(full.id)
        setCurrentOrder(full)
        setLastOrderSync(Date.now())
        setStatus(nextStatus)
        persistActiveOrder(full.id, nextStatus)
        if (full.customerCoordinates) setPickup(full.customerCoordinates)
        if (full.destinationCoordinates) setDestinationPoint(full.destinationCoordinates)
        setScreen(screenForOrderStatus(nextStatus))
      } catch (error) {
        if (!cancelled) {
          if (discardUnavailableOrder(error)) restored = true
          else if (readActiveOrder()?.orderId) setSyncError(true)
        }
      } finally { restoring = false }
    }
    void restore()
    const timer = window.setInterval(restore, 5000)
    window.addEventListener("online", restore)
    window.addEventListener("focus", restore)
    return () => {
      cancelled = true
      window.clearInterval(timer)
      window.removeEventListener("online", restore)
      window.removeEventListener("focus", restore)
    }
    // Session bootstrap is keyed by identity; polling handles subsequent changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customerId, customerAuthToken])

  useEffect(() => {
    if (!orderId) return
    if (screen === "cancelled" || screen === "completed") return

    let cancelled = false

    const applyPolledOrder = (order: OrderResponse) => {
      if (cancelled) return
      const resolvedOrderId = order.id ?? orderId
      const nextStatus = normalizeOrderStatus(order.status)
      if (userInitiatedCancelRef.current && nextStatus !== "cancelled") {
        return
      }
      if (nextStatus === "cancelled") {
        userInitiatedCancelRef.current = false
      }
      if (isTerminalOrderStatus(nextStatus)) {
        if (nextStatus === "cancelled" || nextStatus === "completed") {
          clearActiveOrder()
        }
      }
      setSyncError(false)
      setLastOrderSync(Date.now())
      setCurrentOrder(order)
      if (order.customerCoordinates) setPickup(order.customerCoordinates)
      if (order.destinationCoordinates) setDestinationPoint(order.destinationCoordinates)
      setStatus(nextStatus)
      if (resolvedOrderId) setOrderId(resolvedOrderId)
      persistActiveOrder(resolvedOrderId, nextStatus)
      setScreen((currentScreen) => {
        if (currentScreen === "cancelled" || currentScreen === "completed") {
          return currentScreen
        }
        const targetScreen = screenForOrderStatus(nextStatus)
        if (currentScreen === "tracking" && nextStatus !== "en_route" && nextStatus !== "arrived" && nextStatus !== "in_progress" && nextStatus !== "completed" && nextStatus !== "cancelled") {
          return currentScreen
        }
        if (nextStatus === "accepted") {
          return "accepted"
        }
        return targetScreen
      })
    }

    const refreshOrder = () => {
      if (document.visibilityState !== "visible") return
      getOrder(orderId, customerAuthToken)
        .then(applyPolledOrder)
        .catch(error => { if (!cancelled && !discardUnavailableOrder(error)) setSyncError(true) })
    }

    refreshOrder()
    let pollMs = 2500
    let interval = window.setInterval(refreshOrder, pollMs)

    const setPollInterval = (ms: number) => {
      pollMs = ms
      window.clearInterval(interval)
      interval = window.setInterval(refreshOrder, pollMs)
    }

    const stopRealtime = subscribeOrderEvents(
      orderId,
      () => {
        if (!cancelled) refreshOrder()
      },
      {
        accessToken: customerAuthToken,
        onConnected: () => {
          if (!cancelled) setPollInterval(20000)
        },
        onDisconnected: () => {
          if (!cancelled) setPollInterval(2500)
        },
      },
    )

    const onVisibility = () => {
      if (document.visibilityState === "visible") refreshOrder()
    }
    document.addEventListener("visibilitychange", onVisibility)
    window.addEventListener("focus", refreshOrder)
    window.addEventListener("online", refreshOrder)
    return () => {
      cancelled = true
      window.clearInterval(interval)
      stopRealtime()
      document.removeEventListener("visibilitychange", onVisibility)
      window.removeEventListener("focus", refreshOrder)
      window.removeEventListener("online", refreshOrder)
    }
  }, [orderId, screen, customerAuthToken])

  const serviceLabel = useMemo(() => services.find((item) => item.key === selectedService)?.label ?? "Евакуатор", [selectedService])
  const orderDistanceKm = useMemo(() => resolveOrderDistanceKm(selectedService, pickup, destinationPoint), [pickup, destinationPoint, selectedService])
  const breakdown = useMemo(() => calculatePrice(selectedService, orderDistanceKm), [orderDistanceKm, selectedService])

  const applyPickup = (point: Point, message = "Місце подачі оновлено вручну.") => {
    manualPickupRef.current = true
    geoRequestGenRef.current += 1
    explicitGeoInFlightRef.current = false
    pickupRef.current = point
    setPickup(point)
    // Do not write manual map picks into the shared GPS cache — that poisoned
    // partner/landing reopen with a dragged customer pin.
    setGeoState("success")
    setGeoMessage(message)
  }

  const confirmPickupLocation = () => {
    if (!isWithinUkraineServiceArea(pickup)) return
    if (serviceRequiresDestination(selectedService)) {
      // Keep map centered on the client until they pick a real destination.
      setDestination("")
      setDestinationResolved(false)
      setDestinationPoint(pickup)
      setScreen("destination")
      return
    }
    const onSite = resolveServiceDestination(selectedService, pickup)
    setDestination(onSite.destination)
    setDestinationResolved(true)
    setDestinationPoint(onSite.destinationPoint)
    setScreen("details")
  }

  const applyOnSiteDestination = () => {
    const onSite = resolveServiceDestination(selectedService, pickup)
    setDestination(onSite.destination)
    setDestinationResolved(true)
    setDestinationPoint(onSite.destinationPoint)
    setScreen("details")
  }

  const setDestinationFromMap = (point: Point) => {
    setDestinationCandidate(true)
    setDestinationPoint(point)
    setDestination(`Точка на карті ${point.lat.toFixed(4)}, ${point.lng.toFixed(4)}`)
    setDestinationResolved(false)
  }

  const setDestinationFromAddress = (point: Point, label: string) => {
    setDestinationCandidate(true)
    setDestinationPoint(point)
    setDestination(label)
    setDestinationResolved(false)
  }

  const submitOrder = async () => {
    if (loading) return
    if (!isCustomerReadyForOrder(customerProfile)) { setCustomerVerificationError("Заповніть контактні дані та підтвердьте телефон перед надсиланням."); return }
    if (selectedService === "mechanic" && serviceDetails.answers.issue === "other" && customerComment.trim().length < 5) return
    if (!serviceDetailsComplete(serviceDetails)) {
      setScreen("details")
      return
    }
    setLoading(true)
    try {
      const fromTelegram = Boolean(telegramContext.initData)
      const customerSession = await ensureCustomerSession()
      const payload = {
        source: fromTelegram ? "telegram-mini-app" : "web",
        customerId: customerSession.customerId,
        service: selectedService,
        customerLocation: geoState === "success" || geoState === "telegram" ? sanitizeLocation(addressLabel) : sanitizeLocation(orderInput.customerLocation),
        customerCoordinates: pickup,
        destination: serviceRequiresDestination(selectedService)
          ? sanitizeLocation(destination)
          : (destination.trim() ? sanitizeLocation(destination) : ON_SITE_DESTINATION_LABEL),
        destinationCoordinates: serviceRequiresDestination(selectedService) ? destinationPoint : pickup,
        serviceDetails,
        vehicleState: summarizeServiceDetails(serviceDetails),
        customerComment: customerComment.trim() || undefined,
        distanceKm: breakdown.distanceKm,
        notify: Boolean(telegramContext.chatId && telegramContext.initData),
        chatId: telegramContext.chatId,
        telegramInitData: telegramContext.initData,
        telegramUserId: telegramContext.user?.id,
        telegramUsername: telegramContext.user?.username,
        telegramFirstName: telegramContext.user?.first_name,
      }

      const errors = validateCustomerOrderInput({
        service: selectedService,
        customerLocation: payload.customerLocation,
        destination: payload.destination,
        distanceKm: payload.distanceKm,
      })

      if (errors.length > 0) {
        throw new Error("Validation failed")
      }

      const response = await createOrder(payload, customerSession.token)
      const nextStatus = normalizeOrderStatus(response.status ?? "searching")
      userInitiatedCancelRef.current = false
      setOrderId(response.id)
      setCurrentOrder(response)
      setStatus(nextStatus)
      if (response.id) persistActiveOrder(response.id, nextStatus)
      setScreen("searching")
    } catch {
      setScreen("error")
    } finally {
      setLoading(false)
    }
  }

  const cancelOrder = async () => {
    if (!orderId || cancelling) return
    const confirmed = await confirm({
      title: "Скасувати заявку?",
      description: "Партнер отримає сповіщення про скасування.",
      confirmLabel: "Скасувати заявку",
      cancelLabel: "Залишити заявку",
      danger: true,
    })
    if (!confirmed) return
    setCancelling(true)
    setCancelError(undefined)
    try {
      const cancelledOrder = await cancelOrderRequest(orderId, customerAuthToken)
      setCurrentOrder(cancelledOrder)
      userInitiatedCancelRef.current = true
      setStatus("cancelled")
      setScreen("cancelled")
      clearActiveOrder()
    } catch {
      setCancelError("Не вдалося скасувати заявку. Спробуйте ще раз.")
    } finally {
      setCancelling(false)
    }
  }

  const replaceUnreachablePartner = async () => {
    if (!orderId || cancelling || !currentOrder) return
    if (!await confirm({
      title: "Знайти іншого партнера?",
      description: "Поточну заявку буде скасовано. Перевірте дані та надішліть нову заявку. Попередній партнер може ще бути в дорозі — спробуйте спочатку зв’язатися з ним.",
      confirmLabel: "Скасувати та перевірити нову заявку",
      cancelLabel: "Залишити поточну заявку",
      danger: true,
    })) return
    setCancelling(true)
    setCancelError(undefined)
    try {
      await cancelOrderRequest(orderId, customerAuthToken)
      userInitiatedCancelRef.current = true
      clearActiveOrder()
      setOrderId(undefined)
      const service = (currentOrder.service || "tow") as ServiceKey
      setSelectedService(service)
      setServiceDetails(currentOrder.serviceDetails || createServiceDetails(service))
      setCustomerComment(currentOrder.customerComment || "")
      setDestination(currentOrder.destination || "")
      setDestinationResolved(true)
      manualPickupRef.current = true
      setCurrentOrder(undefined)
      setStatus("draft")
      setScreen("review")
    } catch {
      setCancelError("Не вдалося скасувати поточну заявку. Нову заявку не створено. Спробуйте ще раз.")
    } finally { setCancelling(false) }
  }

  const retryOrderDispatch = useCallback(() => {
    if (!orderId) return
    retryDispatch(orderId, customerAuthToken)
      .then((order) => {
        setCurrentOrder(order)
        setStatus(normalizeOrderStatus(order.status))
        setSyncError(false)
        setLastOrderSync(Date.now())
      })
      .catch(() => setSyncError(true))
  }, [orderId, customerAuthToken])

  const verifyCustomerProfile = async (draft: CustomerProfile) => {
    const phoneValidation = validateUkraineMobilePhone(draft.phone || "")
    if (!phoneValidation.valid) {
      setCustomerVerificationError(phoneValidation.error || "Введіть коректний номер телефону")
      return
    }

    setRegisteredPhone(undefined)
    setCustomerVerificationSaving(true)
    setCustomerVerificationError(undefined)
    try {
      const customerSession = await ensureCustomerSession()
      const savedProfile = await updateCustomerProfile(customerSession.customerId, {
        name: draft.name,
        phone: phoneValidation.e164,
        email: draft.email,
        telegram: draft.telegram,
        city: draft.city,
      }, customerSession.token)
      setCustomerProfile((profile) => ({ ...profile, ...savedProfile }))
      if (typeof window !== "undefined") {
        window.sessionStorage.setItem("pomichBootstrapProfile", JSON.stringify(savedProfile))
        window.localStorage.setItem("pomichClientName", savedProfile.name || "")
        window.localStorage.setItem("pomichClientVerification", savedProfile.verificationStatus || "unverified")
      }
    } catch (err) {
      if (err instanceof ApiRequestError && err.code === "phone_already_registered") {
        setRegisteredPhone(phoneValidation.e164)
        setCustomerVerificationError(err.message)
      } else {
        setCustomerVerificationError(messageFromFetchError(err, "Не вдалося зберегти профіль. Спробуйте ще раз."))
      }
    } finally {
      setCustomerVerificationSaving(false)
    }
  }

  const startTracking = () => {
    setScreen("tracking")
  }

  const confirmProposedPrice = async () => {
    if (!orderId || priceConfirming) return
    setPriceConfirming(true)
    setPriceConfirmError(undefined)
    try {
      const order = await confirmOrderPrice(orderId, customerAuthToken)
      setCurrentOrder(order)
      const nextStatus = normalizeOrderStatus(order.status)
      setStatus(nextStatus)
      persistActiveOrder(orderId, nextStatus)
      setScreen(screenForOrderStatus(nextStatus))
    } catch {
      setPriceConfirmError("Не вдалося підтвердити ціну. Спробуйте ще раз.")
    } finally {
      setPriceConfirming(false)
    }
  }

  const restart = useCallback(() => {
    userInitiatedCancelRef.current = false
    setScreen("home")
    setStatus("draft")
    setOrderId(undefined)
    setCurrentOrder(undefined)
    setCustomerReviewSaving(false)
    setCustomerReviewError(undefined)
    setCustomerReviewSubmitted(false)
    setCancelError(undefined)
    setCancelling(false)
    setSelectedService("tow")
    setServiceDetails(createServiceDetails("tow"))
    setCustomerComment("")
    setDestination("")
    setDestinationResolved(false)
    clearActiveOrder()
  }, [])

  const submitCustomerOrderReview = useCallback(async ({ rating, comment }: { rating: number; comment: string }) => {
    if (!orderId || customerReviewSaving) return
    if (currentOrder?.customerReview?.rating) {
      setCustomerReviewSubmitted(true)
      return
    }
    setCustomerReviewSaving(true)
    setCustomerReviewError(undefined)
    const markDone = (order?: typeof currentOrder) => {
      if (order) setCurrentOrder(order)
      setCustomerReviewSubmitted(true)
      setCustomerReviewError(undefined)
    }
    try {
      const authorId = currentOrder?.customerId || customerId
      const updated = await submitOrderReview(
        orderId,
        {
          role: "customer",
          rating,
          comment,
          authorId,
        },
        customerAuthToken,
      )
      markDone(updated)
    } catch (err) {
      try {
        const refreshed = await getOrder(orderId, customerAuthToken)
        if (refreshed?.customerReview?.rating) {
          markDone(refreshed)
          return
        }
      } catch {
        /* ignore */
      }
      const message = messageFromFetchError(err, "Не вдалося зберегти оцінку. Спробуйте ще раз.")
      // Idempotent: review already saved — treat as success and unlock continue/logout flow.
      if (message.includes("already") || message.includes("вже") || /REVIEW_ALREADY/i.test(String(err))) {
        try {
          const refreshed = await getOrder(orderId, customerAuthToken)
          markDone(refreshed)
        } catch {
          markDone()
        }
      } else {
        setCustomerReviewError(message)
      }
    } finally {
      setCustomerReviewSaving(false)
    }
  }, [orderId, customerId, customerAuthToken, currentOrder?.customerId, currentOrder?.customerReview?.rating, customerReviewSaving])

  const { isTelegram, haptic } = useTelegramUx()
  const needsContact = ["location", "destination", "details", "review"].includes(screen) && !isCustomerReadyForOrder(customerProfile)

  const goBackScreen = useCallback(() => {
    haptic("light")
    if (needsContact || screen === "location") setScreen("home")
    else if (screen === "destination") setScreen("location")
    else if (screen === "details") setScreen(serviceRequiresDestination(selectedService) ? "destination" : "location")
    else if (screen === "review") setScreen("details")
    else setScreen("home")
  }, [needsContact, screen, haptic, selectedService])

  const mainButtonOnClick = useCallback(() => {
    switch (screen) {
      case "location":
        haptic("medium")
        confirmPickupLocation()
        break
      case "destination":
        haptic("medium")
        if (serviceRequiresDestination(selectedService)) {
          if (destinationResolved) setScreen("details")
        } else {
          applyOnSiteDestination()
        }
        break
      case "details":
        haptic("medium")
        if (serviceDetailsComplete(serviceDetails)) setScreen("review")
        break
      case "review":
        haptic("medium")
        submitOrder()
        break
      case "assigned":
        haptic("light")
        startTracking()
        break
      case "completed":
      case "cancelled":
        haptic("light")
        // Review is optional — never trap the user on the completed screen.
        restart()
        break
      case "error":
        haptic("light")
        setScreen("review")
        break
      default:
        break
    }
  }, [screen, haptic, verifyCustomerProfile, confirmPickupLocation, applyOnSiteDestination, destinationResolved, selectedService, serviceDetails, submitOrder, startTracking, restart, customerReviewSubmitted, currentOrder?.customerReview?.rating])

  const mainButtonText = useMemo(() => {
    switch (screen) {
      case "location":
        return "Підтвердити місце"
      case "destination":
        return "Далі"
      case "details":
        return "Далі"
      case "review":
        return "Надіслати заявку"
      case "assigned":
        return "Дивитися маршрут"
      case "completed":
        return "Нова заявка"
      case "cancelled":
        return "Нова заявка"
      case "error":
        return "Повторити"
      default:
        return ""
    }
  }, [screen])

  const customerReviewDone = customerReviewSubmitted || Boolean(currentOrder?.customerReview?.rating)
  const mainButtonVisible =
    ["location", "destination", "details", "review", "assigned", "cancelled", "completed", "error"].includes(screen)
  const mainButtonEnabled =
    screen === "location" ? isWithinUkraineServiceArea(pickup) :
    screen === "destination" ? (serviceRequiresDestination(selectedService) ? destinationResolved : true) :
    screen === "details" ? serviceDetailsComplete(serviceDetails) :
    screen === "review" ? !loading && isCustomerReadyForOrder(customerProfile) && !(selectedService === "mechanic" && serviceDetails.answers.issue === "other" && customerComment.trim().length < 5) :
    mainButtonVisible

  useTelegramMainButton({
    text: mainButtonText,
    visible: isTelegram && !needsContact && mainButtonVisible,
    enabled: mainButtonEnabled,
    loading: screen === "review" && loading,
    onClick: mainButtonOnClick,
  })

  const nativeStepBack = useTelegramBackButton({
    visible: isTelegram && ["location", "destination", "details", "review"].includes(screen),
    onClick: goBackScreen,
  })

  const screenContent = (() => {
    if (needsContact) {
      return (
        <RideScreen pickup={pickup} defaultSnap="expanded">
          <StepBack onBack={goBackScreen} hide={nativeStepBack} />
          <SheetHeading title="Контакт для заявки" subtitle="Підтвердьте номер, щоб партнер міг зв’язатися з вами. Обрану послугу збережено." />
          {isCustomerProfileComplete(customerProfile) && customerAuthToken ? (
            <OtpVerificationPanel profile={customerProfile} customerToken={customerAuthToken} isTelegram={isTelegram}
              telegramBotKind="customer" onVerified={setCustomerProfile} />
          ) : (
            <CustomerTrustPanel profile={customerProfile} saving={customerVerificationSaving}
              error={customerVerificationError} onVerify={verifyCustomerProfile}
              registeredPhone={registeredPhone}
              onLogin={!isTelegram && onExistingPhone ? (phone) => onExistingPhone(phone, selectedService) : undefined} />
          )}
        </RideScreen>
      )
    }

  switch (screen) {
    case "location":
      return (
        <LocationStep
          pickup={pickup}
          serviceKey={selectedService}
          addressLabel={addressLabel}
          geoMessage={geoMessage}
          geoLoading={geoLoading}
          geoError={geoError}
          recenterTrigger={geoRecenterTrigger}
          geoSpeedMps={geoSpeedMps}
          hideBack={nativeStepBack}
          onPick={(point) => applyPickup(point)}
          onRetryGeo={retryGeolocation}
          onBack={() => setScreen("home")}
          onNext={confirmPickupLocation}
        />
      )
    case "destination":
      return (
        <DestinationStep
          pickup={pickup}
          destination={destinationPoint}
          value={destination}
          serviceKey={selectedService}
          geoSpeedMps={geoSpeedMps}
          hideBack={nativeStepBack}
          isTelegram={isTelegram}
          onPick={setDestinationFromMap}
          onResolvedAddress={setDestinationFromAddress}
          onChange={(value) => { setDestination(value); setDestinationCandidate(false); setDestinationResolved(false) }}
          destinationResolved={destinationResolved}
          destinationCandidate={destinationCandidate}
          onConfirmDestination={() => { if (destinationCandidate) setDestinationResolved(true) }}
          onBack={() => setScreen("location")}
          onNext={() => setScreen("details")}
          onSkipOnSite={applyOnSiteDestination}
        />
      )
    case "details":
      return <DetailsStep pickup={pickup} destination={destinationPoint} details={serviceDetails} hideBack={nativeStepBack} isTelegram={isTelegram} onChange={setServiceDetails} onBack={() => setScreen(serviceRequiresDestination(selectedService) ? "destination" : "location")} onNext={() => setScreen("review")} />
    case "review":
      return (
        <ReviewStep
          serviceLabel={serviceLabel}
          serviceKey={selectedService}
          addressLabel={addressLabel}
          destination={destination}
          pickup={pickup}
          destinationPoint={destinationPoint}
          serviceDetails={serviceDetails}
          customerComment={customerComment}
          onCustomerCommentChange={setCustomerComment}
          loading={loading}
          hideBack={nativeStepBack}
          isTelegram={isTelegram}
          canSubmit={isCustomerReadyForOrder(customerProfile)}
          onConfirm={submitOrder}
          onBack={() => setScreen("details")}
        />
      )
    case "searching":
      return <SearchingStep orderId={orderId} status={status} order={displayOrder} pickup={pickup} destination={destinationPoint} cancelError={cancelError} cancelling={cancelling} onCancel={cancelOrder} onRetryDispatch={retryOrderDispatch} />
    case "accepted":
      return <AcceptedStep orderId={orderId} status={status} order={displayOrder} pickup={pickup} destination={destinationPoint} confirming={priceConfirming} confirmError={priceConfirmError} cancelError={cancelError} cancelling={cancelling} onConfirmPrice={confirmProposedPrice} onCancel={cancelOrder} />
    case "assigned":
      return <AssignedStep orderId={orderId} status={status} order={displayOrder} pickup={pickup} destination={destinationPoint} isTelegram={isTelegram} cancelError={cancelError} cancelling={cancelling} onTrack={startTracking} onCancel={cancelOrder} />
    case "tracking":
      return <TrackingStep orderId={orderId} status={status} order={displayOrder} pickup={pickup} destination={destinationPoint} cancelError={cancelError} cancelling={cancelling} onCancel={cancelOrder} />
    case "arrived":
      return <ArrivedStep orderId={orderId} status={status} order={displayOrder} pickup={pickup} destination={destinationPoint} cancelError={cancelError} cancelling={cancelling} onCancel={cancelOrder} />
    case "in_progress":
      return <InProgressStep orderId={orderId} status={status} order={displayOrder} pickup={pickup} destination={destinationPoint} cancelError={cancelError} cancelling={cancelling} onCancel={cancelOrder} />
    case "completed":
      return (
        <OrderFinalStep
          orderId={orderId}
          status="completed"
          order={displayOrder}
          pickup={pickup}
          destination={destinationPoint}
          onRestart={restart}
          showAction={!isTelegram}
          reviewMode="customer"
          reviewSaving={customerReviewSaving}
          reviewError={customerReviewError}
          reviewSubmitted={customerReviewDone}
          onSubmitReview={submitCustomerOrderReview}
        />
      )
    case "cancelled":
      return <OrderFinalStep orderId={orderId} status="cancelled" autoDismiss={false} pickup={pickup} destination={destinationPoint} onRestart={restart} showAction={!isTelegram} />
    case "error":
      return <OrderErrorStep pickup={pickup} destination={destinationPoint} onRetry={() => setScreen("review")} showAction={!isTelegram} />
    case "home":
    default:
      return <HomeStep pickup={pickup} locationLabel={`${geoState === "telegram" ? "Точка з Telegram — перевірте актуальність" : manualPickupRef.current ? "Точку обрано вручну" : geoState === "success" ? "Точка з пристрою — перевірте актуальність" : readCachedGeoPosition() ? "Збережена точка — перевірте актуальність" : "Карта за замовчуванням — оберіть точку або натисніть «Оновити»"}: ${addressLabel || geoMessage}`} serviceCity={serviceCity} providers={liveNearbyProviders} providersLoading={liveNearbyLoading} geoLoading={geoLoading} geoError={geoError} recenterTrigger={geoRecenterTrigger} geoSpeedMps={geoSpeedMps} onRetryGeo={retryGeolocation} onOpenGeoSettings={openGeoSettings} onServiceCityChange={applyServiceCity} onSelect={(service) => { if (service !== selectedService) { setServiceDetails(createServiceDetails(service)); setCustomerComment(""); setDestination(""); setDestinationResolved(false); setDestinationPoint(pickup) }; setSelectedService(service); setScreen("location") }} />
  }
  })()

  const showOrderTools = Boolean(orderId) && ["searching", "accepted", "assigned", "tracking", "arrived", "in_progress", "completed", "cancelled"].includes(screen)
  const syncStale = syncError || Boolean(lastOrderSync && reliabilityNow - lastOrderSync > 45000 && isActiveOrderStatus(status))
  const orderTools = showOrderTools ? <aside aria-label="Стан зв’язку та підтримка" style={{ position: "relative", zIndex: 30, padding: "8px 14px", background: "var(--pomich-bg)" }}>
      {syncStale ? <p role="alert">Немає актуального зв’язку із сервером. Заявка збережена. {lastOrderSync ? `Останнє оновлення: ${new Date(lastOrderSync).toLocaleTimeString("uk-UA")}.` : "Відновлюємо стан заявки…"} Повторюємо підключення автоматично.</p> : null}
      {currentOrder?.assignedProvider && isActiveOrderStatus(status) ? <p role="status">
        {!providerFresh ? "Немає свіжої геолокації партнера. Час прибуття уточнюється. Зв’яжіться з партнером або повідомте про проблему." : displayOrder?.assignedProvider?.etaMinutes ? "Час прибуття орієнтовний, за дорожнім маршрутом, без урахування поточних заторів." : "Геолокація партнера актуальна. Час прибуття уточнюється."}
        {approachDelayed ? " Час прибуття збільшився більш ніж на 5 хвилин." : ""}
        {currentOrder.assignedProvider.lastLocationAt ? ` Позиція від ${new Date(currentOrder.assignedProvider.lastLocationAt).toLocaleTimeString("uk-UA")}.` : ""}
      </p> : null}
      {currentOrder?.assignedProvider && !providerFresh && ["accepted", "assigned", "tracking"].includes(screen) ? <SecondaryButton label="Знайти іншого партнера" disabled={cancelling || syncStale} onClick={replaceUnreachablePartner} /> : null}
      {orderId ? <OrderSupport key={orderId} orderId={orderId} token={customerAuthToken} /> : null}
    </aside> : null
  return <RideScreenFooterContext.Provider value={orderTools}>{screenContent}</RideScreenFooterContext.Provider>
}
