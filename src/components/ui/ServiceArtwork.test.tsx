import { cleanup, render } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import ServiceArtwork from "./ServiceArtwork"

afterEach(cleanup)

describe("service reference artwork", () => {
  it.each([
    ["tow", 0, 0], ["battery", 50, 0], ["wheel", 100, 0],
    ["fuel", 0, 100], ["lockout", 50, 100], ["mechanic", 100, 100],
  ] as const)("maps %s to its own 3 × 2 studio crop", (service, x, y) => {
    const { container } = render(<ServiceArtwork service={service} />)
    expect(container.firstElementChild).toHaveAttribute("aria-hidden", "true")
    expect((container.firstElementChild as HTMLElement).style.backgroundPosition)
      .toBe(`${x}% ${y}%`)
  })

  it("leaves the descriptive service label as the accessible button name", () => {
    const { getByRole } = render(<button><ServiceArtwork service="wheel" />Шиномонтаж</button>)
    expect(getByRole("button", { name: "Шиномонтаж" })).toBeInTheDocument()
  })
})
