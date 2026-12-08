import type { Measurement } from './data'

export type QualityState = 'passed' | 'missing' | 'review' | 'unverified' | 'info'
export type QualityGroup = 'quality' | 'validation' | 'method' | 'runtime'
type QualityInput = Pick<Measurement, 'qc' | 'value' | 'value_text'>

const validationFlags = new Set([
  'agricultural_accuracy_unverified',
  'classification_crop_domain_unverified',
  'custom_formula_unvalidated',
  'legacy_heuristic_unvalidated',
  'radiometric_scaling_unverified',
  'training_gsd_unknown',
  'candidate_leaf_unvalidated',
])
const methodFlags = new Set(['window_local_threshold'])
const runtimeFlags = new Set(['cuda_fallback_cpu'])

/** Presentation only: raw QC flags, scientific filters and exported evidence stay unchanged. */
export function measurementQuality(row: QualityInput) {
  const groups: Record<QualityGroup, string[]> = {
    quality: [], validation: [], method: [], runtime: [],
  }
  for (const flag of row.qc) {
    const group = runtimeFlags.has(flag) ? 'runtime'
      : methodFlags.has(flag) ? 'method'
        : validationFlags.has(flag) ? 'validation' : 'quality'
    groups[group].push(flag)
  }
  const state: QualityState = row.value === null && !row.value_text ? 'missing'
    : groups.quality.length ? 'review'
      : groups.validation.length ? 'unverified'
        : row.qc.length ? 'info' : 'passed'
  const count = state === 'review' || state === 'missing' ? groups.quality.length
    : state === 'unverified' ? groups.validation.length
      : state === 'info' ? groups.method.length + groups.runtime.length : 0
  return {
    state,
    count,
    groups: (Object.entries(groups) as [QualityGroup, string[]][])
      .filter(([, flags]) => flags.length)
      .map(([kind, flags]) => ({ kind, flags })),
    hasDetails: row.qc.length > 0,
  }
}
