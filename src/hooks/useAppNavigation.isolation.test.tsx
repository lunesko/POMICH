import { act, renderHook } from "@testing-library/react"
import { expect, it } from "vitest"
import { useAppNavigation, type AppNavigationState } from "./useAppNavigation"

const initial: AppNavigationState = {
  role: null, showOnboarding: false, pendingRole: null, startAtRoleSelect: false,
  loginMode: false, showLanding: true, showCabinet: false, cabinetInitialEditing: false,
  forceRolePicker: false, rolePickerKey: 0, onboardingSessionKey: 0, entryScreen: null,
  cabinetFocus: "profile", providerEntryScreen: undefined,
}

it("isolates navigation across mounts and preserves batched functional updates", () => {
  const first = renderHook(() => useAppNavigation(initial))
  const second = renderHook(() => useAppNavigation(initial))
  act(() => {
    first.result.current.setRole("provider")
    first.result.current.setRolePickerKey(key => key + 1)
    first.result.current.setRolePickerKey(key => key + 1)
  })
  expect(first.result.current.rolePickerKey).toBe(2)
  expect(second.result.current.role).toBeNull()
  expect(first.result.current.role).toBe("provider")
  first.unmount()
  second.unmount()
})
