import "./VisualSystem.css"

const LOGO_SOURCE = "/pomich-logo-transparent.png"

export default function BrandLogo({ compact = false, wordmarkOnDark = false }: {
  compact?: boolean
  wordmarkOnDark?: boolean
}) {
  const artwork = (
    <img
      src={LOGO_SOURCE}
      alt="POMICH"
      width={2172}
      height={724}
      draggable={false}
      style={{
        display: "block",
        width: wordmarkOnDark ? "100%" : compact ? 96 : 148,
        maxWidth: "100%",
        height: "auto",
        flexShrink: 0,
        objectFit: "contain",
      }}
    />
  )
  if (!wordmarkOnDark) return artwork

  return (
    <span className="pomich-brand-logo-dark" style={{ width: compact ? 96 : 148 }}>
      {artwork}
      <span className="pomich-brand-logo-dark__wordmark" aria-hidden="true" />
    </span>
  )
}
