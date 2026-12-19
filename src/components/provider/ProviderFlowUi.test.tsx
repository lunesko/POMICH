import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, expect, it } from "vitest"
import { CustomerContact } from "./ProviderFlowUi"

afterEach(cleanup)

it("shows call and chat actions for an assigned customer", () => {
  render(
    <CustomerContact
      order={{
        customerPhone: "+380671110001",
        customerIdentity: { type: "telegram", username: "guest_chat_user" },
      }}
    />,
  )
  expect(screen.getByRole("button", { name: /Подзвонити клієнту/ })).toBeInTheDocument()
  expect(screen.getByRole("button", { name: "Чат із клієнтом" })).toBeInTheDocument()
})

it("hides contact actions when the partner has no customer phone or telegram", () => {
  const { container } = render(<CustomerContact order={{ customerIdentity: { type: "guest" } }} />)
  expect(container).toBeEmptyDOMElement()
})
