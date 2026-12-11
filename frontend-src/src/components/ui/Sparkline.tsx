import { memo } from 'react'

// Tiny dependency-free SVG sparkline (one <path>); ~100x cheaper than a
// chart library for a 60-point strip that updates once a second.
export const Sparkline = memo(function Sparkline({
  data,
  width = 72,
  height = 22,
  className = '',
  label,
}: {
  data: number[]
  width?: number
  height?: number
  className?: string
  label?: string
}) {
  const max = Math.max(1, ...data)
  const step = width / Math.max(1, data.length - 1)
  const pts = data.map((v, i) => `${(i * step).toFixed(1)},${(height - 1 - (v / max) * (height - 3)).toFixed(1)}`)
  const line = `M${pts.join('L')}`
  const area = `${line}L${width},${height}L0,${height}Z`
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className={className} role="img" aria-label={label}>
      <path d={area} fill="currentColor" opacity={0.16} />
      <path d={line} fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  )
})
