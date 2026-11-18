const UNITS = [
  { size: 1e9, suffix: 'B' },
  { size: 1e6, suffix: 'M' },
  { size: 1e3, suffix: 'K' },
]

/** Human-readable token count: 950, 12.23K, 1.5M; at most two decimals, trailing zeros dropped. */
export function formatTokens(value: number): string {
  if (!Number.isFinite(value)) return '0'
  const sign = value < 0 ? '-' : ''
  const absolute = Math.abs(value)
  for (const [index, unit] of UNITS.entries()) {
    if (absolute < unit.size) continue
    const scaled = Math.round((absolute / unit.size) * 100) / 100
    // 999,995 rounds to 1000K; promote it to the next unit instead.
    if (scaled >= 1000 && index > 0) return `${sign}1${UNITS[index - 1].suffix}`
    return `${sign}${Number(scaled.toFixed(2))}${unit.suffix}`
  }
  const rounded = Math.round(absolute * 100) / 100
  if (rounded >= 1000) return `${sign}1K`
  return `${sign}${Number(rounded.toFixed(2))}`
}
