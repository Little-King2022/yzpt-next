import { describe, expect, it } from 'vitest'
import { fromLonLat, transform } from 'ol/proj'
import {
  amapProjection,
  basemapMode,
  gcjToWgs,
  wgsToGcj,
  createBasemapLayers,
} from '../../src/map/basemap'

describe('AMap display coordinates', () => {
  it('matches a known Beijing GCJ-02 coordinate', () => {
    const shifted = wgsToGcj([116.404, 39.915])
    expect(shifted[0]).toBeCloseTo(116.4102445, 6)
    expect(shifted[1]).toBeCloseTo(39.9164043, 6)
  })
  it.each([
    [118.8, 32],
    [120.2, 33.4],
    [116.404, 39.915],
    [-0.12, 51.5],
  ])('round trips coordinates without mutating input (%s, %s)', (lon, lat) => {
    const point = [lon, lat],
      result = gcjToWgs(wgsToGcj(point))
    expect(result[0]).toBeCloseTo(lon, 8)
    expect(result[1]).toBeCloseTo(lat, 8)
    expect(point).toEqual([lon, lat])
    const projected = fromLonLat(point)
    const roundTrip = transform(
      transform(projected, 'EPSG:3857', amapProjection),
      amapProjection,
      'EPSG:3857',
    )
    expect(roundTrip[0]).toBeCloseTo(projected[0], 3)
    expect(roundTrip[1]).toBeCloseTo(projected[1], 3)
  })
  it('keeps overseas coordinates unchanged', () => {
    expect(wgsToGcj([-74, 40])).toEqual([-74, 40])
  })
})
describe('basemap selection', () => {
  it('falls back to offline mode for missing or invalid preferences', () => {
    expect(basemapMode(null)).toBe('none')
    expect(basemapMode('invalid')).toBe('none')
    expect(basemapMode('hybrid')).toBe('hybrid')
  })
  it('keeps basemaps below imagery and only enables the chosen sources', () => {
    const maps = createBasemapLayers(() => {})
    for (const [mode, visible] of [
      ['none', [false, false, false]],
      ['road', [true, false, false]],
      ['satellite', [false, true, false]],
      ['hybrid', [false, true, true]],
    ] as const) {
      maps.select(mode)
      expect(maps.layers.map((layer) => layer.getVisible())).toEqual(visible)
    }
    expect(maps.layers.every((layer) => layer.getZIndex()! < 0)).toBe(true)
    maps.dispose()
  })
})
