import type { RecordView } from '../stores/workbench'
import { resolutionUnit } from '../app/crs'

export function formatRasterResolution(values: number[] | undefined, unit?: string) {
  if (!values?.length || values.some((value) => !Number.isFinite(value) || value <= 0)) return '—'
  const formatted = new Intl.NumberFormat('zh-CN', {
    maximumSignificantDigits: 6,
    useGrouping: false,
  })
  const dimensions = values[1] && values[0] !== values[1] ? values.slice(0, 2) : [values[0]]
  const size = dimensions.map((value) => formatted.format(value)).join(' × ')
  const suffix = unit ? resolutionUnit(unit) : ''
  return suffix === '°' ? size + suffix : [size, suffix].filter(Boolean).join(' ')
}

export interface BandInfo {
  index: number
  name: string
  role?: string
}
export function bandList(record: RecordView | undefined): BandInfo[] {
  const meta = record?.data.meta as { bands?: BandInfo[]; count?: number } | undefined
  if (meta?.bands?.length) return meta.bands
  return Array.from({ length: meta?.count || 0 }, (_, index) => ({
    index: index + 1,
    name: `B${index + 1}`,
  }))
}
const roleIndex = (bands: BandInfo[], role: string) =>
  bands.find((band) => band.role === role)?.index

/** Band combinations for the common display presets; null when the sensor cannot provide one. */
export function bandPresets(record: RecordView | undefined) {
  const bands = bandList(record)
  const red = roleIndex(bands, 'red'),
    green = roleIndex(bands, 'green'),
    blue = roleIndex(bands, 'blue'),
    nir = roleIndex(bands, 'nir')
  const trueColor = red && green && blue ? [red, green, blue] : bands.length >= 3 ? [1, 2, 3] : [1]
  const falseColor =
    nir && red && green ? [nir, red, green] : bands.length >= 5 ? [bands.length, 3, 2] : null
  return { trueColor, falseColor }
}
export function sameBands(a: number[] | undefined, b: number[] | null) {
  return !!a && !!b && a.length === b.length && a.every((value, index) => value === b[index])
}
