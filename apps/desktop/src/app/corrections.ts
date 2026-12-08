import type { components } from '../api/schema'
import type { ControlPoint } from './controlPoints'
import type { Parameters } from './tools'

type Schemas = components['schemas']
export type CorrectionMode = 'radiometric' | 'atmospheric' | 'geometric' | 'registration'
export type NumericInput = number | ''
export type PointDraft = { id: string } & Record<Exclude<keyof ControlPoint, 'id'>, NumericInput>
export function spatialResampling(role: unknown): CorrectionDraft['resampling'][] {
  return role === 'plot_mask' || role === 'semantic_class_mask'
    ? ['nearest', 'mode']
    : ['nearest', 'bilinear', 'cubic', 'average']
}
export type CoefficientKey = 'gains' | 'offsets' | 'xa' | 'xb' | 'xc'
export interface CorrectionDraft {
  version: 2
  source: string[]
  reference: string[]
  referenceObservation: string
  name: string
  method:
    Schemas['Radiometric']['method'] | Schemas['Atmospheric']['method'] | 'affine' | 'automatic'
  outputQuantity: NonNullable<Schemas['Radiometric']['output_quantity']> | ''
  inputQuantity: Schemas['Atmospheric']['input_quantity'] | ''
  coefficients: Record<CoefficientKey, NumericInput[]>
  panels: { dn: NumericInput[]; reflectance: NumericInput[] }[]
  darkPercentile: NumericInput
  darkReflectance: NumericInput
  crs: string
  resolution: NumericInput
  resampling: NonNullable<Schemas['Geometric']['resampling']>
  points: PointDraft[]
}
export function initialDraft(
  mode: CorrectionMode,
  observation: string,
  source?: { id: string; crs: string },
): CorrectionDraft {
  return {
    version: 2,
    source: source ? [source.id] : [],
    reference: [],
    referenceObservation: observation,
    name: '',
    method: mode === 'radiometric' ? 'gain_offset' : mode === 'atmospheric' ? 'dos1' : 'affine',
    outputQuantity: '',
    inputQuantity: '',
    coefficients: { gains: [], offsets: [], xa: [], xb: [], xc: [] },
    panels: [
      { dn: [], reflectance: [] },
      { dn: [], reflectance: [] },
    ],
    darkPercentile: 0.01,
    darkReflectance: 0.01,
    crs: source?.crs || 'EPSG:3857',
    resolution: '',
    resampling: 'nearest',
    points: [],
  }
}
export function restoreDraft(
  initial: CorrectionDraft,
  saved?: Record<string, unknown>,
): CorrectionDraft {
  if (!saved) return initial
  if (saved.version === 2) return { ...initial, ...saved } as CorrectionDraft
  // Geometric destination picks in the original draft window used map coordinates.
  return {
    ...initial,
    source: Array.isArray(saved.source) ? saved.source : initial.source,
    reference: Array.isArray(saved.reference) ? saved.reference : [],
    points: Array.isArray(saved.points) ? saved.points : [],
    crs: 'EPSG:3857',
    name:
      typeof saved.output === 'string'
        ? saved.output
            .split(/[\\/]/)
            .pop()
            ?.replace(/\.tiff?$/i, '') || ''
        : '',
  }
}
const finite = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value)
export function requiredCalibrationInput(mode: CorrectionMode, method: CorrectionDraft['method']) {
  if (mode === 'radiometric') return 'digital_number'
  if (mode === 'atmospheric') return method === 'sixs_coefficients' ? 'radiance' : 'toa_reflectance'
  return null
}
const validBands = (values: NumericInput[], count: number): values is number[] =>
  count > 0 && values.length === count && Array.from(values).every(finite)
export function completePoint(value: PointDraft): value is ControlPoint {
  return [value.src_x, value.src_y, value.dst_x, value.dst_y].every(finite)
}
function spansPlane(points: ControlPoint[], side: 'src' | 'dst') {
  const x = `${side}_x` as const,
    y = `${side}_y` as const
  const first = points[0]
  const second = points.find((point) => point[x] !== first[x] || point[y] !== first[y])
  if (!second) return false
  const dx = second[x] - first[x],
    dy = second[y] - first[y]
  return points.some(
    (point) =>
      Math.abs(dx * (point[y] - first[y]) - dy * (point[x] - first[x])) >
      Number.EPSILON *
        64 *
        Math.hypot(dx, dy) *
        Math.hypot(point[x] - first[x], point[y] - first[y]),
  )
}
export function correctionParameters(
  mode: CorrectionMode,
  state: CorrectionDraft,
  observation: string,
  bandCount: number,
  referenceAvailable: boolean,
): Parameters | null {
  if (state.source.length !== 1 || !bandCount) return null
  const base = {
    observation_id: observation,
    inputs: [{ dataset_id: state.source[0] }],
    name: state.name.trim(),
    resampling: state.resampling,
  }
  const { gains, offsets, xa, xb, xc } = state.coefficients
  if (mode === 'radiometric') {
    if (
      state.method === 'gain_offset' &&
      state.outputQuantity &&
      validBands(gains, bandCount) &&
      gains.every((v) => v > 0) &&
      validBands(offsets, bandCount)
    )
      return {
        ...base,
        tool: mode,
        method: state.method,
        gains,
        offsets,
        output_quantity: state.outputQuantity,
      }
    if (state.method !== 'empirical_line' || state.panels.length < 2) return null
    const panels: Schemas['PanelReading'][] = []
    for (const { dn, reflectance } of state.panels) {
      if (
        !validBands(dn, bandCount) ||
        !validBands(reflectance, bandCount) ||
        reflectance.some((n) => n < 0 || n > 1)
      )
        return null
      panels.push({ dn, reflectance })
    }
    return { ...base, tool: mode, method: state.method, panels }
  }
  if (mode === 'atmospheric') {
    if (
      state.method === 'dos1' &&
      state.inputQuantity === 'toa_reflectance' &&
      finite(state.darkPercentile) &&
      state.darkPercentile > 0 &&
      state.darkPercentile <= 5 &&
      finite(state.darkReflectance) &&
      state.darkReflectance >= 0 &&
      state.darkReflectance < 1
    )
      return {
        ...base,
        tool: mode,
        method: state.method,
        input_quantity: state.inputQuantity,
        dark_percentile: state.darkPercentile,
        dark_reflectance: state.darkReflectance,
      }
    if (
      state.method === 'sixs_coefficients' &&
      state.inputQuantity === 'radiance' &&
      validBands(xa, bandCount) &&
      xa.every((v) => v > 0) &&
      validBands(xb, bandCount) &&
      validBands(xc, bandCount) &&
      xc.every((v) => v >= 0 && v <= 1)
    )
      return {
        ...base,
        tool: mode,
        method: state.method,
        input_quantity: state.inputQuantity,
        dark_percentile: 0.01,
        dark_reflectance: 0.01,
        xa,
        xb,
        xc,
      }
    return null
  }
  if (mode === 'registration' && state.method === 'automatic') {
    if (!referenceAvailable || state.reference[0] === state.source[0]) return null
    return {
      ...base,
      tool: mode,
      inputs: [...base.inputs, { dataset_id: state.reference[0] }],
      method: 'automatic',
      resampling: state.resampling,
    }
  }
  const points = state.points
  if (
    points.length < 3 ||
    points.length > 4096 ||
    !points.every(completePoint) ||
    !spansPlane(points, 'src') ||
    !spansPlane(points, 'dst')
  )
    return null
  const spatial = { ...base, points, method: 'affine' as const }
  if (mode === 'registration')
    return referenceAvailable && state.reference[0] && state.reference[0] !== state.source[0]
      ? { ...spatial, tool: mode, inputs: [...base.inputs, { dataset_id: state.reference[0] }] }
      : null
  if (
    !state.crs ||
    (state.resolution !== '' && (!finite(state.resolution) || state.resolution <= 0))
  )
    return null
  return {
    ...spatial,
    tool: mode,
    crs: state.crs,
    resolution: state.resolution === '' ? null : state.resolution,
  }
}
