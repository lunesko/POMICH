import { useEffect, useMemo, useRef, useState } from "react"

import {
  createGuestCustomerSession,
  createTelegramCustomerSession,
  getProviderPublicProfile,
  getUserAccount,
  setUserPreferredRole,
  updateCustomerProfile,
  messageFromFetchError,
  type AuthSession,
  type CustomerProfile,
} from "../../api/client"
import {
  authSessionStorageKey,
  detectStoredCustomerMismatch,
  clearCustomerAuthStorage,
  clearExplicitLogout,
  guestSessionCustomerIdForRestore,
  isExplicitLogout,
  markSessionMismatchNotice,
  persistCustomerId,
  purgeStaleCustomerSessions,
  readPersistedCustomerId,
  readStoredAuthSession,
  readStoredCustomerAuthSession,
  storeAuthSession,
} from "../../lib/auth"
import { DEFAULT_CUSTOMER_NAME, isCustomerProfileComplete, isCustomerVerified } from "../../lib/customerProfile"
import { enrichProfileWithTelegram, readBootstrapProfileForCustomer, resolveCustomerAuthSession } from "../../lib/customerSession"
import {
  isReturningClient,
  isReturningPartner,
  isStoredProfileNameMismatch,
  hydrateClientFromPartner,
  mergeAccountProfile,
  mergePreservedAccountStatus,
  readBootstrapProfile,
  resolvePartnerIdentity,
  resolveProviderIdForCustomer,
  storeLinkedProviderId,
  type UserAccountStatus,
  type UserRole,
} from "../../lib/userAccount"
import { getTelegramContext } from "../../telegram"
import { getActiveProviderId, type Role } from "../../lib/constants"
import { readCachedProviderProfile, writeCachedProviderProfile } from "../../lib/providerProfileCache"
import { writeCityUserPicked, writePreferredCity } from "../../lib/preferredCity"
import ClientRegistrationScreen from "./ClientRegistrationScreen"
import ClientLoginScreen from "./ClientLoginScreen"
import RoleSelectionScreen from "./RoleSelectionScreen"
import { OtpVerificationPanel } from "../ui/OtpVerificationPanel"
import FormContainer, { FormHeader } from "../layout/FormContainer"

type OnboardingPhase = "boot" | "role-select" | "login-client" | "register-client" | "verify-client" | "ready"

interface OnboardingGateProps {
  skip?: boolean
  /** When set, skip boot and show role picker immediately (e.g. user clicked «Зареєструватися»). */
  startAtRoleSelect?: boolean
  /** Returning user via «Увійти» or Telegram reopen — restore session and skip re-registration when possible. */
  recoveryPhone?: string
  loginMode?: boolean
  /** In-memory account kept during «Змінити роль» so API re-fetch cannot drop registration flags. */
  preservedAccount?: UserAccountStatus | null
  initialRole?: Role | null
  onReady: (payload: { role: Extract<Role, "customer" | "provider">; account: UserAccountStatus; customerToken?: string }) => void
  onShowLanding: () => void
  onLogout?: () => void
}

function applySession(session: AuthSession) {
  const customerId = session.customerId ?? session.subjectId
  if (!customerId || !session.accessToken) return customerId
  storeAuthSession(authSessionStorageKey("customer", customerId), session)
  persistCustomerId(customerId)
  return customerId
}

function logOnboarding(event: string, detail?: Record<string, unknown>) {
  if (import.meta.env.DEV) {
    console.info(`[OnboardingGate] ${event}`, detail ?? "")
  }
}

/** Telegram Mini App: initData session replaces phone OTP login screen. */
function shouldUsePhoneLogin(loginMode: boolean, telegramContext: ReturnType<typeof getTelegramContext>): boolean {
  return loginMode && !telegramContext.initData
}

function needsClientOtpVerification(
  profile?: CustomerProfile,
  account?: UserAccountStatus | null,
): boolean {
  if (!profile || !isCustomerProfileComplete(profile)) return false
  if (isCustomerVerified(profile)) return false
  // Partner phone already verified for this cabinet — do not block role switch with a second OTP.
  if (account && isReturningPartner(account)) return false
  return true
}

function resolveMergedAccountStatus(
  status: UserAccountStatus,
  customerId: string,
  telegramContext: ReturnType<typeof getTelegramContext>,
  sources?: { profile?: CustomerProfile; account?: UserAccountStatus | null },
): UserAccountStatus {
  const storedProfile = enrichProfileWithTelegram(
    sources?.profile ?? status.profile ?? sources?.account?.profile ?? readBootstrapProfileForCustomer(customerId),
    telegramContext,
    customerId,
  )
  return mergeAccountProfile(status, storedProfile)
}

export default function OnboardingGate({ skip, startAtRoleSelect, recoveryPhone, loginMode = false, preservedAccount, initialRole, onReady, onShowLanding, onLogout }: OnboardingGateProps) {
  const telegramContext = useMemo(() => getTelegramContext(), [])
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  const [phase, setPhase] = useState<OnboardingPhase>(skip ? "ready" : "boot")
  const [account, setAccount] = useState<UserAccountStatus | null>(null)
  const [customerId, setCustomerId] = useState<string>(() => readPersistedCustomerId(telegramContext.chatId))
  const [customerToken, setCustomerToken] = useState<string | undefined>()
  const [profile, setProfile] = useState<CustomerProfile | undefined>()
  const initialPreferredRole = initialRole === "customer" || initialRole === "provider" ? initialRole : null
  const [pendingLoginRole, setPendingLoginRole] = useState<Extract<Role, "customer" | "provider"> | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string>()
  useEffect(() => {
    if (skip) return
    let cancelled = false

    function finishFromAccount(status: UserAccountStatus, token: string | undefined, preferred: Extract<Role, "customer" | "provider"> | null) {
      if (cancelled) return

      const mergedStatus = mergePreservedAccountStatus(status, preservedAccount)
      const effectivePreferred = loginMode ? preferred || "customer" : preferred

      logOnboarding("finishFromAccount", {
        loginMode,
        preferred,
        effectivePreferred,
        clientRegistered: mergedStatus.clientRegistered,
        providerRegistered: mergedStatus.providerRegistered,
        needsOnboarding: mergedStatus.needsOnboarding,
        returning: isReturningClient(mergedStatus),
        returningPartner: isReturningPartner(mergedStatus),
        customerId: mergedStatus.customerId,
      })

      // Role switch / explicit role picker: keep the restored session and let the user choose.
      if (startAtRoleSelect && !initialPreferredRole && !loginMode) {
        setAccount(mergedStatus)
        if (token) setCustomerToken(token)
        if (mergedStatus.profile) setProfile(mergedStatus.profile)
        setPhase("role-select")
        return
      }

      // Web re-login as partner: restore linked provider instead of blank registration.
      if (loginMode && effectivePreferred === "provider") {
        if (!token && shouldUsePhoneLogin(loginMode, telegramContext)) {
          setPhase("login-client")
          return
        }
        if (isReturningPartner(mergedStatus)) {
          if (mergedStatus.linkedProviderId) storeLinkedProviderId(mergedStatus.linkedProviderId)
          onReadyRef.current({ role: "provider", account: mergedStatus, customerToken: token })
          setPhase("ready")
          return
        }
        if (shouldUsePhoneLogin(loginMode, telegramContext)) {
          setPhase("login-client")
          return
        }
        onReadyRef.current({ role: "provider", account: mergedStatus, customerToken: token })
        setPhase("ready")
        return
      }

      if (isReturningClient(mergedStatus) && effectivePreferred !== "provider") {
        if (needsClientOtpVerification(mergedStatus.profile, mergedStatus)) {
          if (mergedStatus.profile) setProfile(mergedStatus.profile)
          // Returning / WebApp reopen: show OTP UI; user must tap «Надіслати код».
          setPhase("verify-client")
          return
        }
        onReadyRef.current({ role: "customer", account: mergedStatus, customerToken: token })
        setPhase("ready")
        return
      }

      if (mergedStatus.needsOnboarding) {
        if (effectivePreferred === "customer" && !isReturningClient(mergedStatus)) {
          if (shouldUsePhoneLogin(loginMode, telegramContext)) {
            setPhase("login-client")
            return
          }
          setPhase("register-client")
          return
        }
        if (effectivePreferred === "provider" && !isReturningPartner(mergedStatus)) {
          if (shouldUsePhoneLogin(loginMode, telegramContext)) {
            setPhase("login-client")
            return
          }
          onReadyRef.current({ role: "provider", account: mergedStatus, customerToken: token })
          setPhase("ready")
          return
        }
        setPhase("role-select")
        return
      }

      const role = (effectivePreferred || mergedStatus.preferredRole || "customer") as Extract<Role, "customer" | "provider">
      onReadyRef.current({ role, account: mergedStatus, customerToken: token })
      setPhase("ready")
    }

    async function restoreCustomerSession() {
      const resolved = await resolveCustomerAuthSession(telegramContext, { explicitSignIn: loginMode })
      return {
        resolvedCustomerId: resolved.customerId,
        token: resolved.token,
        status: resolved.account ?? (await getUserAccount(resolved.customerId, resolved.token, telegramContext.initData)),
        profile: resolved.profile,
      }
    }

    async function boot() {
      try {
        if (isExplicitLogout(telegramContext.chatId) && !loginMode && !startAtRoleSelect) {
          onShowLanding()
          return
        }

        // An existing guest session must not bypass explicit account recovery.
        if (recoveryPhone && shouldUsePhoneLogin(loginMode, telegramContext)) {
          setPhase("login-client")
          return
        }
        // Web «Увійти» / partner re-login must not mint a fresh guest before phone OTP.
        if (shouldUsePhoneLogin(loginMode, telegramContext)) {
          const stored = readStoredCustomerAuthSession({ telegramChatId: telegramContext.chatId })
          if (!stored?.token) {
            setPhase("login-client")
            return
          }
        }

        // Role switch: parent already has the account — skip a second session restore.
        if (startAtRoleSelect && preservedAccount && !loginMode) {
          let token: string | undefined
          if (preservedAccount.customerId) {
            token = readStoredAuthSession(
              authSessionStorageKey("customer", preservedAccount.customerId),
              "customer",
              preservedAccount.customerId,
            )
          }
          if (!token) {
            token = readStoredCustomerAuthSession({ telegramChatId: telegramContext.chatId })?.token
          }
          setAccount(preservedAccount)
          if (preservedAccount.customerId) setCustomerId(preservedAccount.customerId)
          if (token) setCustomerToken(token)
          if (preservedAccount.profile) setProfile(preservedAccount.profile)
          if (preservedAccount.linkedProviderId) storeLinkedProviderId(preservedAccount.linkedProviderId)
          setPhase("role-select")
          return
        }

        const activeCustomerId = readPersistedCustomerId(telegramContext.chatId)
        if (telegramContext.chatId && detectStoredCustomerMismatch(telegramContext.chatId)) {
          clearCustomerAuthStorage()
          markSessionMismatchNotice("telegram-stale-web")
        }
        purgeStaleCustomerSessions(activeCustomerId)

        const { resolvedCustomerId, token, status, profile: sessionProfile } = await restoreCustomerSession()
        if (cancelled) return

        purgeStaleCustomerSessions(resolvedCustomerId)

        setAccount(status)
        setCustomerId(resolvedCustomerId)
        setCustomerToken(token)
        if (sessionProfile) setProfile(sessionProfile)
        else if (status.profile) setProfile(status.profile)

        if (status.linkedProviderId) storeLinkedProviderId(status.linkedProviderId)
        else if (initialPreferredRole === "provider" || status.preferredRole === "provider") {
          const linkedId = resolveProviderIdForCustomer(resolvedCustomerId, status.linkedProviderId)
          if (linkedId) storeLinkedProviderId(linkedId)
        }

        const preferred = loginMode ? initialPreferredRole || "customer" : initialPreferredRole
        const mergedStatus = mergePreservedAccountStatus(
          resolveMergedAccountStatus(status, resolvedCustomerId, telegramContext, {
            profile: sessionProfile ?? status.profile,
            account: status,
          }),
          preservedAccount,
        )
        setAccount(mergedStatus)
        finishFromAccount(mergedStatus, token, preferred)
      } catch (err) {
        logOnboarding("boot.failed", { error: err instanceof Error ? err.message : String(err) })
        if (!cancelled) {
          if (startAtRoleSelect && !loginMode) {
            setPhase("role-select")
          } else if (shouldUsePhoneLogin(loginMode, telegramContext)) {
            setPhase("login-client")
          } else if (telegramContext.initData) {
            setPhase(initialPreferredRole === "customer" ? "register-client" : "role-select")
          } else {
            setPhase("role-select")
          }
        }
      }
    }

    boot()
    return () => {
      cancelled = true
    }
  }, [skip, startAtRoleSelect, recoveryPhone, loginMode, preservedAccount, telegramContext.chatId, telegramContext.initData, initialPreferredRole])

  const handleRoleSelect = async (role: Extract<Role, "customer" | "provider">) => {
    if (saving) return
    setSaving(true)
    setError(undefined)
    try {
      clearExplicitLogout()
      let token = customerToken
      let activeCustomerId = customerId
      if (!token) {
        const stored = readStoredCustomerAuthSession({ telegramChatId: telegramContext.chatId })
        if (stored?.token) {
          token = stored.token
          activeCustomerId = stored.customerId
          setCustomerId(activeCustomerId)
          setCustomerToken(token)
        }
      }
      if (!token) {
        if (role === "provider" && shouldUsePhoneLogin(true, telegramContext)) {
          setPendingLoginRole("provider")
          setPhase("login-client")
          return
        }
        try {
          const session = telegramContext.initData
            ? await createTelegramCustomerSession(telegramContext.initData, telegramContext.botKind)
            : await createGuestCustomerSession(guestSessionCustomerIdForRestore(customerId))
          activeCustomerId = applySession(session) ?? customerId
          token = session.accessToken
          setCustomerId(activeCustomerId)
          setCustomerToken(token)
        } catch {
          if (role === "customer") {
            setPhase("register-client")
            return
          }
          onReadyRef.current({
            role: "provider",
            account: {
              customerId: activeCustomerId,
              preferredRole: "provider",
              linkedProviderId: resolveProviderIdForCustomer(activeCustomerId),
              rolesRegistered: [],
              clientRegistered: false,
              providerRegistered: false,
              needsOnboarding: true,
            },
          })
          setPhase("ready")
          return
        }
      }

      let status: UserAccountStatus
      try {
        status = await setUserPreferredRole(activeCustomerId, role, token)
      } catch {
        status = account ?? {
          customerId: activeCustomerId,
          preferredRole: role as UserRole,
          linkedProviderId: role === "provider" ? resolveProviderIdForCustomer(activeCustomerId) : "",
          rolesRegistered: [],
          clientRegistered: false,
          providerRegistered: false,
          needsOnboarding: true,
        }
      }

      const mergedStatus = hydrateClientFromPartner(
        mergePreservedAccountStatus(
          resolveMergedAccountStatus(status, activeCustomerId, telegramContext, {
            profile,
            account,
          }),
          preservedAccount,
        ),
      )
      setAccount(mergedStatus)
      if (mergedStatus.linkedProviderId) {
        storeLinkedProviderId(mergedStatus.linkedProviderId)
      } else if (role === "provider") {
        const linkedId = resolveProviderIdForCustomer(activeCustomerId, mergedStatus.linkedProviderId)
        if (linkedId) storeLinkedProviderId(linkedId)
      }

      if (role === "customer" && !isReturningClient(mergedStatus)) {
        // Registered partner → client: never open empty «Реєстрація клієнта».
        let partnerHydrated = hydrateClientFromPartner(mergedStatus)

        if (!isReturningClient(partnerHydrated)) {
          const identity = resolvePartnerIdentity(partnerHydrated)
          if (identity.linkedProviderId && (!identity.name || !identity.phone)) {
            try {
              const publicProfile = await getProviderPublicProfile(identity.linkedProviderId)
              const providerName = String(publicProfile?.name || "").trim()
              const providerPhone = String(publicProfile?.phone || "").trim()
              const providerCity = String(publicProfile?.city || "").trim()
              if (providerName || providerPhone) {
                writeCachedProviderProfile({
                  id: identity.linkedProviderId,
                  name: providerName || identity.name || "Партнер POMICH",
                  phone: providerPhone || identity.phone,
                  city: providerCity || identity.city,
                  status: "offline",
                  verificationStatus:
                    publicProfile?.verificationStatus === "verified" ? "verified" : "unverified",
                  specialties: [],
                  serviceRadiusKm: 15,
                })
                partnerHydrated = hydrateClientFromPartner({
                  ...partnerHydrated,
                  linkedProviderId: identity.linkedProviderId,
                  providerRegistered: true,
                })
              }
            } catch {
              // Public profile may omit phone — fall through to local identity.
            }
          }

          if (!isReturningClient(partnerHydrated)) {
            const retry = resolvePartnerIdentity(partnerHydrated)
            if (retry.name && retry.name !== DEFAULT_CUSTOMER_NAME && retry.phone) {
              partnerHydrated = hydrateClientFromPartner({
                ...partnerHydrated,
                linkedProviderId: retry.linkedProviderId || partnerHydrated.linkedProviderId,
                providerRegistered: true,
                profile: {
                  ...(partnerHydrated.profile || { id: activeCustomerId }),
                  id: partnerHydrated.profile?.id || activeCustomerId,
                  name: retry.name,
                  phone: retry.phone,
                  city: retry.city,
                  verificationStatus: retry.verificationStatus || "unverified",
                },
              })
            }
          }
        }

        if (isReturningClient(partnerHydrated)) {
          setAccount(partnerHydrated)
          if (partnerHydrated.profile) setProfile(partnerHydrated.profile)
          if (partnerHydrated.profile && token) {
            try {
              await updateCustomerProfile(
                activeCustomerId,
                {
                  name: partnerHydrated.profile.name,
                  phone: partnerHydrated.profile.phone,
                  city: partnerHydrated.profile.city,
                },
                token,
              )
            } catch {
              // Local hydrate is enough to enter the client home; server sync can retry later.
            }
          }
          if (needsClientOtpVerification(partnerHydrated.profile, partnerHydrated)) {
            setPhase("verify-client")
            return
          }
          onReadyRef.current({ role, account: partnerHydrated, customerToken: token })
          setPhase("ready")
          return
        }

        if (isReturningPartner(partnerHydrated) || isReturningPartner(mergedStatus)) {
          /* Prefill only as last resort — still avoid a blank form. */
          const linkedId =
            (partnerHydrated.linkedProviderId || "").trim() ||
            resolveProviderIdForCustomer(activeCustomerId, partnerHydrated.linkedProviderId)
          const cached =
            typeof window !== "undefined"
              ? readCachedProviderProfile(linkedId || getActiveProviderId())
              : undefined
          const bootstrap = typeof window !== "undefined" ? readBootstrapProfile() : undefined
          const prefillName = (partnerHydrated.profile?.name || cached?.name || bootstrap?.name || "").trim()
          const prefillPhone = (partnerHydrated.profile?.phone || cached?.phone || bootstrap?.phone || "").trim()
          if (prefillName || prefillPhone) {
            setProfile({
              id: activeCustomerId,
              name: prefillName || DEFAULT_CUSTOMER_NAME,
              phone: prefillPhone || "",
              city: partnerHydrated.profile?.city || cached?.city || bootstrap?.city,
              verificationStatus: partnerHydrated.profile?.verificationStatus || "unverified",
            })
          }
        }
        setPhase("register-client")
        return
      }

      if (role === "customer" && needsClientOtpVerification(mergedStatus.profile, mergedStatus)) {
        if (mergedStatus.profile) setProfile(mergedStatus.profile)
        setPhase("verify-client")
        return
      }

      onReadyRef.current({ role, account: mergedStatus, customerToken: token })
      setPhase("ready")
    } catch (err) {
      if (role === "customer") {
        const fallback = hydrateClientFromPartner(
          mergePreservedAccountStatus(
            account ?? {
              customerId: customerId,
              preferredRole: "customer",
              linkedProviderId: "",
              rolesRegistered: [],
              clientRegistered: false,
              providerRegistered: false,
              needsOnboarding: true,
            },
            preservedAccount,
          ),
        )
        if (isReturningClient(fallback) || isReturningPartner(fallback)) {
          setAccount(fallback)
          if (fallback.profile) setProfile(fallback.profile)
          if (needsClientOtpVerification(fallback.profile, fallback)) {
            setPhase("verify-client")
            return
          }
          if (isReturningClient(fallback) || isReturningPartner(fallback)) {
            /* Partner identity is enough to enter client home — never blank registration. */
            const readyAccount = isReturningClient(fallback)
              ? fallback
              : hydrateClientFromPartner(fallback)
            if (isReturningClient(readyAccount)) {
              setAccount(readyAccount)
              if (readyAccount.profile) setProfile(readyAccount.profile)
              onReadyRef.current({ role: "customer", account: readyAccount, customerToken: customerToken })
              setPhase("ready")
              return
            }
          }
        }
        setPhase("register-client")
        return
      }
      setError(err instanceof Error ? err.message : "Не вдалося зберегти роль.")
    } finally {
      setSaving(false)
    }
  }

  const resolveCustomerSession = async () => {
    if (customerToken && customerId) {
      return { activeCustomerId: customerId, token: customerToken }
    }

    const session = telegramContext.initData
      ? await createTelegramCustomerSession(telegramContext.initData, telegramContext.botKind)
      : await createGuestCustomerSession(guestSessionCustomerIdForRestore(customerId))
    const activeCustomerId = applySession(session) ?? customerId
    const token = session.accessToken
    if (!token) throw new Error("customer_session_missing")
    setCustomerId(activeCustomerId)
    setCustomerToken(token)
    if (session.profile) setProfile(session.profile)
    return { activeCustomerId, token }
  }

  const handleClientRegister = async (payload: { name: string; phone: string; city: string }) => {
    setSaving(true)
    setError(undefined)
    try {
      if (!telegramContext.isTelegram && !telegramContext.initData) {
        const storedName = profile?.name ?? account?.profile?.name ?? readBootstrapProfile()?.name
        if (isStoredProfileNameMismatch(storedName, payload.name)) {
          clearCustomerAuthStorage()
          setCustomerId("customer-web")
          setCustomerToken(undefined)
          setProfile(undefined)
          setAccount(null)
        }
      }

      const { activeCustomerId, token } = await resolveCustomerSession()
      const updated = await updateCustomerProfile(activeCustomerId, payload, token)

      if (updated.id && updated.id !== activeCustomerId) {
        clearCustomerAuthStorage()
        if (typeof window !== "undefined") window.location.reload()
        return
      }

      setProfile(updated)
      if (typeof window !== "undefined") {
        window.sessionStorage.setItem("pomichBootstrapProfile", JSON.stringify(updated))
        if (updated.city) {
          writePreferredCity(updated.city)
          writeCityUserPicked(true)
        }
      }
      const status = await getUserAccount(activeCustomerId, token, telegramContext.initData)
      const merged = mergeAccountProfile({ ...status, profile: updated }, updated)
      setAccount(merged)
      if (needsClientOtpVerification(updated, merged)) {
        // Post-registration OTP step — user must tap «Надіслати код».
        setPhase("verify-client")
        return
      }
      onReadyRef.current({ role: "customer", account: merged, customerToken: token })
      setPhase("ready")
    } catch (err) {
      setError(messageFromFetchError(err, "Не вдалося зберегти профіль. Спробуйте ще раз."))
    } finally {
      setSaving(false)
    }
  }

  const handleClientLogin = async (session: AuthSession) => {
    setSaving(true)
    setError(undefined)
    try {
      clearExplicitLogout()
      const activeCustomerId = applySession(session) ?? session.customerId ?? session.subjectId
      const token = session.accessToken
      if (!activeCustomerId || !token) throw new Error("customer_session_missing")
      let status = mergeAccountProfile(
        session.account ?? (await getUserAccount(activeCustomerId, token, telegramContext.initData)),
        session.profile,
      )
      const targetRole =
        loginMode
          ? initialPreferredRole === "provider" || pendingLoginRole === "provider"
            ? "provider"
            : "customer"
          : initialPreferredRole === "provider" || pendingLoginRole === "provider"
            ? "provider"
            : initialPreferredRole === "customer"
              ? "customer"
              : status.providerRegistered || status.preferredRole === "provider"
                ? "provider"
                : "customer"

      if (targetRole === "provider") {
        try {
          status = await setUserPreferredRole(activeCustomerId, "provider", token)
        } catch {
          // Keep merged session account when role PATCH is temporarily unavailable.
        }
        status = resolveMergedAccountStatus(status, activeCustomerId, telegramContext, { profile: session.profile, account: status })
        if (status.linkedProviderId) storeLinkedProviderId(status.linkedProviderId)
        else {
          const linkedId = resolveProviderIdForCustomer(activeCustomerId, status.linkedProviderId)
          if (linkedId) storeLinkedProviderId(linkedId)
        }
      }

      setCustomerId(activeCustomerId)
      setCustomerToken(token)
      if (session.profile) setProfile(session.profile)
      setAccount(status)
      if (typeof window !== "undefined" && session.profile) {
        window.sessionStorage.setItem("pomichBootstrapProfile", JSON.stringify(session.profile))
      }
      setPendingLoginRole(null)
      onReadyRef.current({ role: targetRole, account: status, customerToken: token })
      setPhase("ready")
    } catch (err) {
      setError(messageFromFetchError(err, "Не вдалося увійти. Спробуйте ще раз."))
    } finally {
      setSaving(false)
    }
  }

  const handleRegistrationLogout = () => {
    clearCustomerAuthStorage()
    setCustomerId(readPersistedCustomerId(telegramContext.chatId))
    setCustomerToken(undefined)
    setProfile(undefined)
    setAccount(null)
    setError(undefined)
    if (onLogout) {
      onLogout()
      return
    }
    onShowLanding()
  }

  const registrationLoggedInAs = (() => {
    if (loginMode) return undefined
    if (telegramContext.isTelegram || telegramContext.initData) return undefined
    const name = (profile?.name ?? account?.profile?.name ?? readBootstrapProfile()?.name ?? "").trim()
    if (!name || name === DEFAULT_CUSTOMER_NAME) return undefined
    return name
  })()

  if (skip) return null

  if (phase === "ready") return null

  if (phase === "boot") {
    return <div className="pomich-boot-screen">Завантажуємо POMICH…</div>
  }

  if (phase === "role-select") {
    return (
      <>
        <RoleSelectionScreen compact={telegramContext.isTelegram} saving={saving} onSelect={handleRoleSelect} onShowLanding={onShowLanding} />
        {error ? <div className="pomich-form-error" style={{ position: "fixed", left: 16, right: 16, bottom: 16, zIndex: 3000 }}>{error}</div> : null}
      </>
    )
  }

  if (phase === "login-client") {
    return (
      <ClientLoginScreen
        initialPhone={recoveryPhone}
        role={pendingLoginRole ?? initialPreferredRole ?? "customer"}
        saving={saving}
        error={error}
        onSubmit={(session) => void handleClientLogin(session)}
        onRegister={() => {
          // Returning partner login: «Немає акаунту?» → fresh partner registration (guest session).
          if (initialPreferredRole === "provider" || pendingLoginRole === "provider") {
            void (async () => {
              setSaving(true)
              setError(undefined)
              try {
                clearExplicitLogout()
                const session = telegramContext.initData
                  ? await createTelegramCustomerSession(telegramContext.initData, telegramContext.botKind)
                  : await createGuestCustomerSession()
                const activeCustomerId = applySession(session) ?? session.customerId ?? session.subjectId
                const token = session.accessToken
                if (!activeCustomerId || !token) throw new Error("customer_session_missing")
                let status: UserAccountStatus
                try {
                  status = await setUserPreferredRole(activeCustomerId, "provider", token)
                } catch {
                  status = {
                    customerId: activeCustomerId,
                    preferredRole: "provider",
                    linkedProviderId: resolveProviderIdForCustomer(activeCustomerId),
                    rolesRegistered: [],
                    clientRegistered: false,
                    providerRegistered: false,
                    needsOnboarding: true,
                    profile: session.profile,
                  }
                }
                if (status.linkedProviderId) storeLinkedProviderId(status.linkedProviderId)
                else {
                  const linkedId = resolveProviderIdForCustomer(activeCustomerId)
                  if (linkedId) storeLinkedProviderId(linkedId)
                }
                setCustomerId(activeCustomerId)
                setCustomerToken(token)
                setAccount(status)
                setPendingLoginRole(null)
                onReadyRef.current({ role: "provider", account: status, customerToken: token })
                setPhase("ready")
              } catch (err) {
                setError(messageFromFetchError(err, "Не вдалося почати реєстрацію партнера."))
              } finally {
                setSaving(false)
              }
            })()
            return
          }
          setPhase("register-client")
        }}
        onBack={onShowLanding}
      />
    )
  }

  if (phase === "verify-client" && profile) {
    return (
      <div className="pomich-themed-shell pomich-map-shell-surface">
        <FormHeader>
          <div className="pomich-header-title">Підтвердження телефону</div>
          <div className="pomich-header-subtitle">
            {telegramContext.isTelegram
              ? "Профіль уже є — лише код з цього чату, без нової реєстрації"
              : "Профіль уже є — код один раз з @pomich_ua_bot, не реєстрація"}
          </div>
        </FormHeader>
        <div style={{ flex: 1, overflow: "auto" }} className="pomich-form-scroll">
          <FormContainer>
            <div className="pomich-form-card">
              <OtpVerificationPanel
                profile={profile}
                customerToken={customerToken}
                isTelegram={telegramContext.isTelegram}
                phone={profile.phone}
                onPhoneSaved={(savedPhone, savedProfile) => {
                  setProfile((prev) => {
                    if (savedProfile) return { ...prev, ...savedProfile } as CustomerProfile
                    if (!prev) return { id: profile.id, name: profile.name, phone: savedPhone, verificationStatus: profile.verificationStatus }
                    return { ...prev, phone: savedPhone }
                  })
                }}
                onVerified={async (saved) => {
                  setProfile(saved)
                  let token = customerToken
                  if (!token) {
                    token =
                      readStoredAuthSession(
                        authSessionStorageKey("customer", customerId),
                        "customer",
                        customerId,
                      ) ||
                      readStoredCustomerAuthSession({ telegramChatId: telegramContext.chatId })?.token
                    if (token) setCustomerToken(token)
                  }
                  if (!token) {
                    setError("Сесію втрачено. Оновіть сторінку або увійдіть знову.")
                    return
                  }
                  const status = await getUserAccount(customerId, token, telegramContext.initData)
                  const merged = hydrateClientFromPartner(mergeAccountProfile({ ...status, profile: saved }, saved))
                  setAccount(merged)
                  onReadyRef.current({ role: "customer", account: merged, customerToken: token })
                  setPhase("ready")
                }}
              />
            </div>
          </FormContainer>
        </div>
      </div>
    )
  }

  const registrationInitialName = (() => {
    if (profile?.name && profile.name !== DEFAULT_CUSTOMER_NAME) return profile.name
    const user = telegramContext.user
    if (!user?.first_name) return ""
    return `${user.first_name}${user.last_name ? ` ${user.last_name}` : ""}`.trim()
  })()

  return (
    <ClientRegistrationScreen
      initialName={registrationInitialName}
      initialPhone={profile?.phone || ""}
      initialCity={profile?.city || (typeof window !== "undefined" ? window.localStorage.getItem("pomichPreferredCity") || undefined : undefined)}
      isTelegram={telegramContext.isTelegram}
      webApp={telegramContext.webApp}
      loggedInAs={registrationLoggedInAs}
      saving={saving}
      error={error}
      onSubmit={handleClientRegister}
      onBack={() => setPhase("role-select")}
      onLogout={registrationLoggedInAs ? handleRegistrationLogout : undefined}
    />
  )
}
