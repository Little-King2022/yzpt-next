import { describe, expect, it } from 'vitest'
import {
  correctionParameters,
  initialDraft,
  restoreDraft,
  spatialResampling,
} from '../../src/app/corrections'
import { formatRasterResolution } from '../../src/map/raster'

describe('correction drafts', () => {
  it('uses class-preserving interpolation for classified and imported mask rasters', () => {
    expect(spatialResampling('plot_mask')).toEqual(['nearest', 'mode'])
    expect(spatialResampling('semantic_class_mask')).toEqual(['nearest', 'mode'])
    expect(spatialResampling('rgb')).toContain('bilinear')
  })
  it('displays geographic, anisotropic and US survey foot grid sizes without rounding to zero', () => {
    expect(formatRasterResolution([0.0001, 0.0001], 'degree')).toBe('0.0001°')
    expect(formatRasterResolution([2, 3], 'US survey foot')).toBe('2 × 3 US survey foot')
    expect(formatRasterResolution([0.04, 0.04], 'metre')).toBe('0.04 m')
    expect(formatRasterResolution([2, 2])).toBe('2')
  })
  const source = { id: 'raster', crs: 'EPSG:32650' }
  it('restores the world coordinates and safe result name of legacy map drafts', () => {
    const points = [{ id: 'p', src_x: 500015, src_y: 3299990, dst_x: 12000000, dst_y: 3250000 }]
    const saved = restoreDraft(initialDraft('geometric', 'obs', source), {
      source: ['raster'],
      points,
      output: 'D:\\研究目录\\校正.tif',
    })
    expect(saved.crs).toBe('EPSG:3857')
    expect(saved.points).toEqual(points)
    expect(saved.name).toBe('校正')
    expect(correctionParameters('geometric', saved, 'obs', 1, false)).toBe(null)
  })
  it('requires three non-collinear pairs in each plane, including after clearing a number input', () => {
    const draft = initialDraft('registration', 'obs', source)
    draft.reference = ['ref']
    draft.points = [
      { id: 'p1', src_x: 0, src_y: 0, dst_x: 10, dst_y: 10 },
      { id: 'p2', src_x: 1, src_y: 1, dst_x: 11, dst_y: 11 },
      { id: 'p3', src_x: 2, src_y: 2, dst_x: 12, dst_y: 12 },
    ]
    expect(correctionParameters('registration', draft, 'obs', 1, true)).toBe(null)
    draft.points[2].src_y = 3
    expect(correctionParameters('registration', draft, 'obs', 1, true)).toBe(null)
    draft.points[2].dst_y = 13
    expect(
      correctionParameters('registration', draft, 'obs', 1, true)?.inputs.map(
        (item) => item.dataset_id,
      ),
    ).toEqual(['raster', 'ref'])
    draft.points[0].src_x = ''
    expect(correctionParameters('registration', draft, 'obs', 1, true)).toBe(null)
    draft.method = 'automatic'
    expect(correctionParameters('registration', draft, 'obs', 1, true)).not.toHaveProperty('points')
  })
  it('requires complete per-band calibration values and a physical output quantity', () => {
    const draft = initialDraft('radiometric', 'obs', source)
    draft.outputQuantity = 'toa_reflectance'
    draft.coefficients.gains[2] = 0.003
    draft.coefficients.offsets = [0, 0, 0]
    expect(correctionParameters('radiometric', draft, 'obs', 3, false)).toBe(null)
    draft.coefficients.gains = [0.003, 0.001, 0.002]
    expect(correctionParameters('radiometric', draft, 'obs', 3, false)).toMatchObject({
      gains: [0.003, 0.001, 0.002],
    })
    draft.method = 'empirical_line'
    draft.panels = [
      { dn: [0, 0, 0], reflectance: [0, 0, 0] },
      { dn: [100, 80, 90], reflectance: [0.8, 0.6, 0.7] },
    ]
    const params = correctionParameters('radiometric', draft, 'obs', 3, false)
    expect(params).toMatchObject({ method: 'empirical_line', panels: draft.panels })
    expect(params).not.toHaveProperty('gains')
  })
  it('requires agreement between atmospheric method and physical input', () => {
    const draft = initialDraft('atmospheric', 'obs', source)
    expect(correctionParameters('atmospheric', draft, 'obs', 1, false)).toBe(null)
    draft.inputQuantity = 'toa_reflectance'
    expect(correctionParameters('atmospheric', draft, 'obs', 1, false)).toMatchObject({
      method: 'dos1',
    })
    draft.method = 'sixs_coefficients'
    draft.coefficients.xa = [0.01]
    draft.coefficients.xb = [0.03]
    draft.coefficients.xc = [0.1]
    expect(correctionParameters('atmospheric', draft, 'obs', 1, false)).toBe(null)
    draft.inputQuantity = 'radiance'
    expect(correctionParameters('atmospheric', draft, 'obs', 1, false)).toMatchObject({
      method: 'sixs_coefficients',
      xa: [0.01],
    })
  })
})
