export function extent(values: number[]): [number, number] {
  const finite = values.filter(Number.isFinite)
  if (!finite.length) return [0, 1]
  const minimum = finite.reduce((current, value) => Math.min(current, value), Infinity)
  const maximum = finite.reduce((current, value) => Math.max(current, value), -Infinity)
  const padding = (maximum - minimum) * 0.08 || Math.max(Math.abs(minimum) * 0.08, 0.1)
  return [minimum - padding, maximum + padding]
}

export function scale(value: number, domain: [number, number], range: [number, number]): number {
  return range[0] + ((value - domain[0]) / (domain[1] - domain[0])) * (range[1] - range[0])
}

export function ticks(domain: [number, number], count = 4): number[] {
  return Array.from(
    { length: count + 1 },
    (_, index) => domain[0] + ((domain[1] - domain[0]) * index) / count,
  )
}

export function correlationColor(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return 'var(--yz-subtle)'
  const strength = Math.min(1, Math.abs(value))
  const rgb = value < 0 ? [84, 118, 177] : [40, 142, 117]
  return `rgba(${rgb.join(',')},${0.09 + strength * 0.78})`
}

export const seriesColors = ['#278e75', '#6588ba', '#b28b49', '#a878aa', '#5d9ca8', '#b96c6c']
