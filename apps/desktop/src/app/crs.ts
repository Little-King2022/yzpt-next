import type { components } from '../api/schema'

type Option = components['schemas']['CrsOption']
export function crsDisplayName(definition?: string | null): string {
  if (!definition) return '—'
  // Preserve compound and vertical qualifiers while keeping raw WKT out of compact labels.
  const name = /^\s*[A-Z][A-Z0-9_]*\s*[[\(]\s*"((?:[^"]|"")*)"/i.exec(definition)?.[1]
  return name?.replace(/""/g, '"') || definition
}

export function defaultTargetCrs(source: string, geographic: boolean, options: Option[]) {
  if (!geographic) return source
  const recommended = options.filter((item) => item.recommended)
  return (
    (
      recommended.find((item) => item.name.startsWith('CGCS2000 / 3-degree Gauss-Kruger')) ||
      recommended.find((item) => item.name.startsWith('WGS 84 / UTM')) ||
      recommended[0]
    )?.code || source
  )
}

export function resolutionUnit(unit: string) {
  if (unit === 'degree') return '°'
  if (unit === 'metre' || unit === 'meter') return 'm'
  return unit
}
