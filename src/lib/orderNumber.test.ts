import { describe, expect, it } from "vitest"
import { orderNumberLabel, shortOrderId } from "./orderNumber"

describe("shortOrderId", () => {
  it("shortens generated order ids but keeps both ends", () => {
    expect(shortOrderId("PM-68417aad6edf426ebdaa0af60e084ae7")).toBe("PM-68417…4ae7")
    expect(orderNumberLabel("PM-68417aad6edf426ebdaa0af60e084ae7")).toBe("#PM-68417…4ae7")
  })

  it("keeps short ids and handles empty values", () => {
    expect(shortOrderId("PM-123")).toBe("PM-123")
    expect(shortOrderId(undefined)).toBe("—")
    expect(shortOrderId("  ")).toBe("—")
  })
})
