import { expect, it } from 'vitest'
import { graduatedColor, legend, quantileBreaks } from '../../src/map/style'

it('keeps missing measurements out of quantiles while preserving real zero values', () => {
  expect(quantileBreaks([null, undefined, '', 0, 10], 2)).toEqual([0, 10])
  expect(graduatedColor(null, [0, 10])).toBe('#9aa5a1')
  expect(graduatedColor(0, [0, 10])).not.toBe('#9aa5a1')
  expect(quantileBreaks([null, undefined, ''])).toEqual([])
  expect(
    legend({ mode: 'graduated', field: '__measurement', color: '', label: '' }, [null]),
  ).toEqual([])
})
