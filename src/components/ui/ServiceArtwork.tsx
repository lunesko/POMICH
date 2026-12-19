import { useId } from "react"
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
  const filterId = `pomich-artwork-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`
  return (
    <span
      aria-hidden="true"
      className={["pomich-service-artwork", className].filter(Boolean).join(" ")}
      style={{ backgroundPosition: SPRITE_POSITION[service], filter: `url(#${filterId})` }}
    >
      <svg width="0" height="0" style={{ position: "absolute" }}>
        <filter id={filterId} colorInterpolationFilters="sRGB">
          {/* Key out the WebP's near-white matte and close small gaps in metallic highlights. */}
          <feColorMatrix type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  -2 -2 -2 5.8 0" />
          <feMorphology operator="dilate" radius="1" />
          <feMorphology operator="erode" radius="1" />
          <feGaussianBlur stdDeviation="0.45" result="mask" />
          <feComposite in="SourceGraphic" in2="mask" operator="in" />
        </filter>
      </svg>
    </span>
  )
}
