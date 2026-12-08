import { describe, expect, it } from 'vitest'
import { measurementQuality } from '../../src/phenotyping/quality'

describe('measurement quality presentation', () => {
  it.each([{ value: 0 }, { value: null, value_text: '拔节期' }])('keeps valid numeric or categorical results compact', (row) => {
    expect(measurementQuality({ qc: [], ...row })).toMatchObject({ state: 'passed', count: 0, hasDetails: false })
  })

  it('separates unverified applicability from successful CPU execution', () => {
    const qc = ['agricultural_accuracy_unverified', 'cuda_fallback_cpu', 'classification_crop_domain_unverified']
    const result = measurementQuality({ value: 3, qc })
    expect(result.state).toBe('unverified')
    expect(result.count).toBe(2)
    expect(result.groups).toEqual([
      { kind: 'validation', flags: [qc[0], qc[2]] },
      { kind: 'runtime', flags: [qc[1]] },
    ])
    expect(qc).toEqual(['agricultural_accuracy_unverified', 'cuda_fallback_cpu', 'classification_crop_domain_unverified'])
  })

  it('does not present CPU fallback alone as a quality warning', () => {
    expect(measurementQuality({ value: 8, qc: ['cuda_fallback_cpu'] })).toMatchObject({ state: 'info', count: 1 })
  })

  it('prioritizes actual data quality flags without counting runtime notes as faults', () => {
    const result = measurementQuality({ value: 3, qc: ['low_pixel_count', 'agricultural_accuracy_unverified', 'cuda_fallback_cpu'] })
    expect(result.state).toBe('review')
    expect(result.count).toBe(1)
    expect(result.groups.flatMap((group) => group.flags)).toHaveLength(3)
  })

  it('prioritizes missing values even when method or runtime notes are present', () => {
    expect(measurementQuality({ value: null, qc: ['cuda_fallback_cpu'] })).toMatchObject({ state: 'missing', count: 0, hasDetails: true })
    expect(measurementQuality({ value: null, qc: [] })).toMatchObject({ state: 'missing', hasDetails: false })
  })

  it('retains unknown and repeated flags for inspection', () => {
    const result = measurementQuality({ value: 1, qc: ['new_qc_flag', 'new_qc_flag', 'window_local_threshold'] })
    expect(result.state).toBe('review')
    expect(result.count).toBe(2)
    expect(result.groups).toEqual([
      { kind: 'quality', flags: ['new_qc_flag', 'new_qc_flag'] },
      { kind: 'method', flags: ['window_local_threshold'] },
    ])
  })
})
