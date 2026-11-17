export const CATEGORY_PALETTE = [
  '#f2b705',
  '#2bb3c0',
  '#e8613c',
  '#8f6fd6',
  '#5fbf4f',
  '#e4569b',
  '#3f7fe0',
  '#c99a2e',
  '#3fbf9f',
  '#b0b0b0',
]
export const GRADUATED_RAMP = ['#d73027', '#fc8d59', '#fee08b', '#91cf60', '#1a9850']

export interface LegendEntry {
  label: string
  color: string
}
export interface VectorStyle {
  mode: string
  field: string
  color: string
  label: string
}

/** Stable category → colour assignment based on sorted distinct values. */
export function categoryColors(values: unknown[]) {
  const distinct = [
    ...new Set(values.map((value) => (value === undefined || value === null ? '' : String(value)))),
  ].sort((a, b) => a.localeCompare(b, 'zh-CN', { numeric: true }))
  return new Map(
    distinct.map((value, index) => [value, CATEGORY_PALETTE[index % CATEGORY_PALETTE.length]]),
  )
}

/** Quantile class breaks (upper bounds) for graduated styling. */
export function quantileBreaks(values: unknown[], classes = GRADUATED_RAMP.length) {
  const numbers = values
    .filter((value) => value !== null && value !== undefined && value !== '')
    .map(Number)
    .filter(Number.isFinite)
    .sort((a, b) => a - b)
  if (!numbers.length) return []
  return Array.from(
    { length: classes },
    (_, index) =>
      numbers[
        Math.min(numbers.length - 1, Math.ceil(((index + 1) / classes) * numbers.length) - 1)
      ],
  )
}

export function graduatedColor(value: unknown, breaks: number[]) {
  if (value === null || value === undefined || value === '') return '#9aa5a1'
  const number = Number(value)
  if (!Number.isFinite(number) || !breaks.length) return '#9aa5a1'
  const index = breaks.findIndex((limit) => number <= limit)
  return GRADUATED_RAMP[index < 0 ? GRADUATED_RAMP.length - 1 : index]
}

export function legend(style: VectorStyle, values: unknown[]): LegendEntry[] {
  if (style.mode === 'categorized')
    return [...categoryColors(values)]
      .slice(0, 12)
      .map(([label, color]) => ({ label: label || '—', color }))
  if (style.mode === 'graduated') {
    const breaks = quantileBreaks(values)
    const numbers = values
      .filter((value) => value !== null && value !== undefined && value !== '')
      .map(Number)
      .filter(Number.isFinite)
    let low = numbers.length ? Math.min(...numbers) : 0
    return breaks.map((limit, index) => {
      const entry = { label: `${format(low)} – ${format(limit)}`, color: GRADUATED_RAMP[index] }
      low = limit
      return entry
    })
  }
  return []
}
const format = (value: number) => (Math.abs(value) >= 100 ? value.toFixed(0) : value.toFixed(2))
