import { act, renderHook } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import type { TelegramContext } from "../telegram"
import { useTelegramBackButton } from "./useTelegramUx"

const { useTelegram } = vi.hoisted(() => ({ useTelegram: vi.fn<() => TelegramContext>() }))
vi.mock("./useTelegram", () => ({ useTelegram }))

function mockBackButton(showWorks: boolean) {
  const listeners = new Set<() => void>()
  const button = {
    isVisible: false,
    onClick: vi.fn((handler: () => void) => { listeners.add(handler) }),
    offClick: vi.fn((handler: () => void) => { listeners.delete(handler) }),
    show: vi.fn(() => { button.isVisible = showWorks }),
    hide: vi.fn(() => { button.isVisible = false }),
  }
  return { button, listeners }
}

describe("Telegram native Back", () => {
  it("activates instead of the web back only once, follows the latest step, and detaches", () => {
    const { button, listeners } = mockBackButton(true)
    useTelegram.mockReturnValue({ isTelegram: true, webApp: { BackButton: button, version: "8.0" } })
    const firstBack = vi.fn()
    const nextBack = vi.fn()
    const { result, rerender } = renderHook(({ visible, onClick }) => useTelegramBackButton({ visible, onClick }), { initialProps: { visible: true, onClick: firstBack } })
    expect(result.current).toBe(true)
    expect(listeners.size).toBe(1)
    act(() => listeners.forEach(handler => handler()))
    expect(firstBack).toHaveBeenCalledTimes(1)
    rerender({ visible: true, onClick: nextBack })
    expect(listeners.size).toBe(1)
    act(() => listeners.forEach(handler => handler()))
    expect(firstBack).toHaveBeenCalledTimes(1)
    expect(nextBack).toHaveBeenCalledTimes(1)
    rerender({ visible: false, onClick: nextBack })
    expect(result.current).toBe(false)
    expect(listeners.size).toBe(0)
    expect(button.isVisible).toBe(false)
  })

  it("keeps web Back when Telegram's bridge does not expose a usable button", () => {
    const { button, listeners } = mockBackButton(false)
    useTelegram.mockReturnValue({ isTelegram: true, webApp: { BackButton: button, version: "8.0" } })
    const { result } = renderHook(() => useTelegramBackButton({ visible: true, onClick: vi.fn() }))
    expect(result.current).toBe(false)
    expect(listeners.size).toBe(0)
  })

  it("does not register native Back in legacy Telegram versions", () => {
    const { button } = mockBackButton(true)
    useTelegram.mockReturnValue({ isTelegram: true, webApp: { BackButton: button, version: "6.0" } })
    const { result } = renderHook(() => useTelegramBackButton({ visible: true, onClick: vi.fn() }))
    expect(result.current).toBe(false)
    expect(button.onClick).not.toHaveBeenCalled()
  })
})
