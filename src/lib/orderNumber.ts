/** Human-readable order number for customer and partner screens.
 *  Full ids (PM- + 32 hex) stay in admin tools and support exports. */
export function shortOrderId(id?: string | null): string {
  const value = String(id ?? "").trim()
  if (!value) return "—"
  if (value.length <= 14) return value
  return `${value.slice(0, 8)}…${value.slice(-4)}`
}

export function orderNumberLabel(id?: string | null): string {
  return `#${shortOrderId(id)}`
}
