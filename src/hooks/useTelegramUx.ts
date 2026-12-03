import { useCallback, useEffect, useRef, useState } from "react"
import { applyTelegramTheme, enableTelegramPageScroll, syncAppViewportHeight, telegramHaptic, type TelegramWebApp } from "../telegram"
import { useMobileCompact } from "./useMobileCompact"
import { useTelegram } from "./useTelegram"

interface MainButtonConfig {
  text: string
  visible?: boolean
  enabled?: boolean
  loading?: boolean
  onClick?: () => void
}

interface BackButtonConfig {
  visible?: boolean
  onClick?: () => void
}

export function useTelegramUx() {
  const ctx = useTelegram()
  useMobileCompact()

  useEffect(() => {
    if (!ctx.isTelegram) return
    document.documentElement.classList.add("tg-compact")
    return () => document.documentElement.classList.remove("tg-compact")
  }, [ctx.isTelegram])

  /* Always track visual viewport — mobile Safari chrome clips 100dvh sheets. */
  useEffect(() => {
    const sync = () => syncAppViewportHeight(ctx.webApp)
    sync()
    window.addEventListener("resize", sync)
    window.visualViewport?.addEventListener("resize", sync)
    return () => {
      window.removeEventListener("resize", sync)
      window.visualViewport?.removeEventListener("resize", sync)
    }
  }, [ctx.webApp])

  useEffect(() => {
    if (!ctx.webApp) return

    const webApp = ctx.webApp
    applyTelegramTheme(webApp)

    const syncViewport = () => {
      enableTelegramPageScroll(webApp)
      applyTelegramTheme(webApp)
    }
    const onThemeChanged = () => applyTelegramTheme(webApp)

    syncViewport()
    window.addEventListener("resize", syncViewport)

    const viewportHandler = webApp as TelegramWebApp & {
      onEvent?: (event: string, handler: () => void) => void
      offEvent?: (event: string, handler: () => void) => void
    }
    viewportHandler.onEvent?.("viewportChanged", syncViewport)
    viewportHandler.onEvent?.("safeAreaChanged", syncViewport)
    viewportHandler.onEvent?.("contentSafeAreaChanged", syncViewport)
    viewportHandler.onEvent?.("themeChanged", onThemeChanged)

    return () => {
      window.removeEventListener("resize", syncViewport)
      viewportHandler.offEvent?.("viewportChanged", syncViewport)
      viewportHandler.offEvent?.("safeAreaChanged", syncViewport)
      viewportHandler.offEvent?.("contentSafeAreaChanged", syncViewport)
      viewportHandler.offEvent?.("themeChanged", onThemeChanged)
    }
  }, [ctx.webApp])

  const haptic = useCallback(
    (kind: "light" | "medium" | "heavy" | "selection" | "success" | "error" | "warning" = "light") => {
      telegramHaptic(ctx.webApp, kind)
    },
    [ctx.webApp],
  )

  return { ...ctx, haptic }
}

export function useTelegramMainButton(config: MainButtonConfig) {
  const { webApp, isTelegram } = useTelegram()
  const { text, visible = true, enabled = true, loading = false, onClick } = config

  useEffect(() => {
    const mainButton = webApp?.MainButton
    if (!isTelegram || !mainButton) return

    const handler = () => onClick?.()

    if (!visible) {
      mainButton.hide()
      mainButton.offClick(handler)
      return () => mainButton.offClick(handler)
    }

    mainButton.setText(text)
    mainButton.show()
    if (enabled && !loading) mainButton.enable()
    else mainButton.disable()
    if (loading) mainButton.showProgress?.()
    else mainButton.hideProgress?.()
    mainButton.onClick(handler)

    return () => {
      mainButton.offClick(handler)
      mainButton.hideProgress?.()
      mainButton.hide()
    }
  }, [isTelegram, webApp, text, visible, enabled, loading, onClick])
}

/** Return true only when native Telegram Back replaced the matching in-page action. */
export function useTelegramBackButton(config: BackButtonConfig): boolean {
  const { webApp, isTelegram } = useTelegram()
  const { visible = false, onClick } = config
  const backButton = webApp?.BackButton
  const callback = useRef(onClick)
  const [activeButton, setActiveButton] = useState<typeof backButton>()
  const enabled = isTelegram && visible && Boolean(onClick)

  useEffect(() => {
    callback.current = onClick
  }, [onClick])

  useEffect(() => {
    setActiveButton(undefined)
    if (!enabled || !backButton || !webApp) return
    if (
      typeof backButton.onClick !== "function" || typeof backButton.offClick !== "function" ||
      typeof backButton.show !== "function" || typeof backButton.hide !== "function"
    ) return

    const handler = () => callback.current?.()
    const cleanup = () => {
      // A partially initialized bridge should not suppress the web control.
      try { backButton.offClick(handler) } catch { /* bridge unavailable */ }
      try { backButton.hide() } catch { /* bridge unavailable */ }
    }

    try {
      // Native Back was introduced in Telegram Bot API 6.1.
      const [major, minor] = (webApp.version ?? "").split(".").map(Number)
      const supported = webApp.isVersionAtLeast
        ? webApp.isVersionAtLeast("6.1")
        : major > 6 || (major === 6 && minor >= 1)
      if (!supported) return
      backButton.onClick(handler)
      backButton.show()
      if (backButton.isVisible !== true) {
        cleanup()
        return
      }
      setActiveButton(backButton)
      return cleanup
    } catch {
      cleanup()
    }
  }, [backButton, enabled, webApp])

  return Boolean(enabled && activeButton && activeButton === backButton)
}
