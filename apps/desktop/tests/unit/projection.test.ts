import { beforeEach, expect, it, vi } from 'vitest'
import proj4 from 'proj4'
import GeoJSON from 'ol/format/GeoJSON'
import { ensureProjection } from '../../src/app/pending'

const { resolve } = vi.hoisted(() => ({ resolve: vi.fn() }))
vi.mock('../../src/api/client', () => ({
  api: () => ({ POST: resolve }),
  unwrap: (value: { data: unknown }) => value.data,
  connect: vi.fn(),
  eventStream: vi.fn(),
}))
beforeEach(() => resolve.mockReset())

it('resolves slash-containing compound WKT through a JSON body and renders saved polygons', async () => {
  const code = 'COMPD_CS["WGS 84 / UTM zone 50N + unknown",PROJCS["fixture"]]'
  resolve.mockResolvedValue({
    data: { code, definition: '+proj=utm +zone=50 +datum=WGS84 +units=m +no_defs' },
  })
  await ensureProjection(code)
  expect(resolve).toHaveBeenCalledWith('/api/v1/crs:resolve', { body: { crs: code } })
  const features = new GeoJSON().readFeatures(
    {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          id: 'saved-plot',
          properties: { plot_code: '320902TF01P001' },
          geometry: {
            type: 'Polygon',
            coordinates: [
              [
                [500000, 3300000, 0],
                [500002, 3300000, 0],
                [500002, 3300002, 0],
                [500000, 3300000, 0],
              ],
            ],
          },
        },
      ],
    },
    { dataProjection: code, featureProjection: 'EPSG:3857' },
  )
  expect(features).toHaveLength(1)
  expect(features[0].getId()).toBe('saved-plot')
  expect(features[0].getGeometry()!.getExtent().every(Number.isFinite)).toBe(true)
  expect(proj4(code, 'EPSG:4326', [500000, 3300000])[0]).toBeCloseTo(117)
  await ensureProjection(code)
  expect(resolve).toHaveBeenCalledTimes(1)
})
