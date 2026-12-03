import type { ServiceKey } from "../../lib/pomichDomain"

const SPRITE_POSITION: Record<ServiceKey, string> = {
  tow: "0% 0%",
  battery: "50% 0%",
  wheel: "100% 0%",
  fuel: "0% 100%",
  lockout: "50% 100%",
  mechanic: "100% 100%",
}

/** Decorative paired artwork: the adjacent service label supplies the accessible name. */
export default function ServiceArtwork({ service, className }: {
  service: ServiceKey
  className?: string
}) {
  return (
    <span
      aria-hidden="true"
      className={["pomich-service-artwork", className].filter(Boolean).join(" ")}
      style={{ backgroundPosition: SPRITE_POSITION[service] }}
    />
  )
}
