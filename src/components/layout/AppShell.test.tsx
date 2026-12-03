import { describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"

import { PomichThemeProvider } from "../../context/PomichThemeProvider"
import AppShell from "./AppShell"

function renderShell(ui: ReactNode) {
  return render(<PomichThemeProvider>{ui}</PomichThemeProvider>)
}

describe("AppShell compact header", () => {
  it.each([
    ["customer", true],
    ["provider", true],
    ["customer", false],
    ["provider", false],
  ] as const)("keeps the beta notice out of the map layout for %s (compact: %s)", (role, compact) => {
    const { container } = renderShell(
      <AppShell compact={compact} role={role} onRoleChange={() => undefined}>
        <div data-testid="ride-content">Map content</div>
      </AppShell>,
    )

    const notice = container.querySelector("details.pomich-beta-badge")
    expect(notice?.closest("header")).not.toBeNull()
    expect(notice).not.toHaveAttribute("open")
    expect(container.querySelector(".pomich-app-main")?.children).toHaveLength(1)
    expect(screen.getByTestId("ride-content")).toBeInTheDocument()
  })

  it("opens genuine navigation without leaving the current flow", async () => {
    const user = userEvent.setup()
    const onRoleChange = vi.fn()
    const onOpenCabinet = vi.fn()
    const onSwitchRole = vi.fn()

    renderShell(
      <AppShell
        compact
        role="customer"
        loggedInName="Роман"
        onRoleChange={onRoleChange}
        onOpenCabinet={onOpenCabinet}
        onSwitchRole={onSwitchRole}
      >
        <div>Поточна заявка</div>
      </AppShell>,
    )

    expect(screen.getByText("Роман")).toBeInTheDocument()
    const menu = screen.getByRole("button", { name: "Меню" })
    expect(menu).toHaveAttribute("aria-expanded", "false")
    expect(screen.queryByRole("button", { name: "Змінити роль" })).not.toBeInTheDocument()
    await user.click(menu)
    expect(menu).toHaveAttribute("aria-expanded", "true")
    const navigation = screen.getByRole("navigation", { name: "Навігація застосунку" })
    expect(navigation).toBeVisible()
    expect(screen.getByText("Поточна заявка")).toBeInTheDocument()
    expect(onRoleChange).not.toHaveBeenCalled()
    expect(onSwitchRole).not.toHaveBeenCalled()
    await user.keyboard("{Escape}")
    expect(navigation).not.toBeVisible()
    expect(menu).toHaveFocus()

    await user.click(menu)
    await user.click(screen.getByRole("button", { name: "Змінити роль" }))
    expect(onSwitchRole).toHaveBeenCalledTimes(1)
    expect(onRoleChange).not.toHaveBeenCalled()
    expect(menu).toHaveAttribute("aria-expanded", "false")
    expect(onOpenCabinet).not.toHaveBeenCalled()
  })

  it("keeps Кабінет on the right even without a display name", () => {
    renderShell(
      <AppShell compact role="customer" onRoleChange={() => undefined} onOpenCabinet={() => undefined} onSwitchRole={() => undefined}>
        <div>content</div>
      </AppShell>,
    )

    expect(screen.getByRole("button", { name: /^Кабінет$/i })).toBeInTheDocument()
    expect(screen.queryByText("Кабінет", { selector: ".pomich-app-header-session__name" })).not.toBeInTheDocument()
  })
})
