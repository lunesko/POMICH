import Icon from "../ui/Icon"
import { useEffect, useId, useRef, useState, type ReactNode } from "react"

import type { Role } from "../../lib/constants"
import { ThemeToggle } from "../ui/ThemeToggle"
import BrandLogo from "../ui/BrandLogo"
import BetaNotice from "../ui/BetaNotice"
import "./AppShellNavigation.css"

interface AppShellProps {
  children: ReactNode
  compact: boolean
  role: Role | null
  loggedInName?: string
  onRoleChange: (role: Role | null) => void
  onOpenCabinet?: () => void
  onSwitchRole?: () => void
  onLogout?: () => void
}

function CompactAppNavigation({ onOpenCabinet, onSwitchRole }: Pick<AppShellProps, "onOpenCabinet" | "onSwitchRole">) {
  const id = useId()
  const wrapper = useRef<HTMLDivElement>(null)
  const toggle = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (!open) return
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) setOpen(false)
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !wrapper.current?.contains(document.activeElement)) return
      event.preventDefault()
      setOpen(false)
      toggle.current?.focus()
    }
    document.addEventListener("pointerdown", onPointerDown)
    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("pointerdown", onPointerDown)
      document.removeEventListener("keydown", onKeyDown)
    }
  }, [open])

  if (!onOpenCabinet && !onSwitchRole) return null

  return (
    <div ref={wrapper} className="pomich-compact-navigation">
      <button
        type="button"
        ref={toggle}
        onClick={() => setOpen(value => !value)}
        className="pomich-app-header-menu-btn pomich-compact-navigation__toggle"
        aria-label={open ? "Закрити меню" : "Меню"}
        title={open ? "Закрити меню" : "Меню"}
        aria-expanded={open}
        aria-controls={id}
      >
        <Icon name={open ? "close" : "menu"} />
      </button>
      <nav id={id} aria-label="Навігація застосунку" hidden={!open} className="pomich-compact-navigation__panel">
        {onOpenCabinet ? (
          <button type="button" onClick={() => { setOpen(false); onOpenCabinet() }}>
            <Icon name="user" />
            Кабінет
          </button>
        ) : null}
        {onSwitchRole ? (
          <button type="button" onClick={() => { setOpen(false); onSwitchRole() }}>
            <Icon name="dashboard" />
            Змінити роль
          </button>
        ) : null}
      </nav>
    </div>
  )
}

export function AppShell({
  children,
  compact,
  role,
  loggedInName,
  onRoleChange,
  onOpenCabinet,
  onSwitchRole,
  onLogout,
}: AppShellProps) {
  // Compact chrome: logout only inside cabinet.
  const showLogoutChip = Boolean(onLogout && !compact)
  const sessionLabel = loggedInName?.trim() || ""

  if (compact) {
    return (
      <div className="pomich-tg-app flex flex-col">
        {role ? (
          <header className="pomich-tg-header w-full">
            <div className="pomich-app-header-bar">
              <CompactAppNavigation onOpenCabinet={onOpenCabinet} onSwitchRole={onSwitchRole} />
              {sessionLabel ? (
                <div className="pomich-app-header-session" title={sessionLabel}>
                  <span className="pomich-app-header-session__name">{sessionLabel}</span>
                </div>
              ) : (
                <div className="min-w-0 flex-1" aria-hidden="true" />
              )}
              <div className="pomich-app-header-actions-cluster" role="toolbar" aria-label="Дії">
                <BetaNotice compact />
                <ThemeToggle compact />
                {onOpenCabinet ? (
                  <button
                    type="button"
                    onClick={onOpenCabinet}
                    className="pomich-app-header-chip pomich-app-header-chip--compact"
                    title={sessionLabel ? `Особистий кабінет · ${sessionLabel}` : "Особистий кабінет"}
                    aria-label="Кабінет"
                  >
                    Кабінет
                  </button>
                ) : null}
              </div>
            </div>
          </header>
        ) : null}
        <div className="pomich-tg-main pomich-app-main min-h-0 min-w-0 flex-1">
          {children}
        </div>
      </div>
    )
  }

  return (
    <div className="pomich-themed-shell min-h-dvh">
      {role ? (
        <header className="pomich-tg-header w-full">
          <div className="pomich-app-header-bar" style={{ maxWidth: "80rem", marginInline: "auto", paddingInline: "1.5rem" }}>
            <button type="button" onClick={() => onRoleChange(null)} className="pomich-app-header-brand text-xl">
              <BrandLogo />
            </button>
            {sessionLabel ? (
              <span className="pomich-app-header-session hidden md:inline">
                <span className="pomich-app-header-session__name">Ви увійшли як: {sessionLabel}</span>
              </span>
            ) : null}
            <div className="pomich-app-header-actions-cluster">
              <BetaNotice compact />
              <ThemeToggle />
              {onOpenCabinet ? (
                <button type="button" onClick={onOpenCabinet} className="pomich-app-header-chip pomich-app-header-chip--regular">
                  Кабінет
                </button>
              ) : null}
              {onSwitchRole ? (
                <button type="button" onClick={onSwitchRole} className="pomich-app-header-chip pomich-app-header-chip--regular">
                  Змінити роль
                </button>
              ) : null}
              {showLogoutChip ? (
                <button
                  type="button"
                  onClick={onLogout}
                  className="pomich-app-header-chip pomich-app-header-chip--regular pomich-app-header-chip--muted"
                >
                  Вийти
                </button>
              ) : null}
            </div>
          </div>
        </header>
      ) : null}
      <div className="pomich-app-main min-h-0 flex-1">
        {children}
      </div>
    </div>
  )
}

export default AppShell
