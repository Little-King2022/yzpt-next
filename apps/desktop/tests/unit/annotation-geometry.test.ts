import { describe, expect, it } from 'vitest'
import { mapRing, pixelGeometry } from '../../src/modelops/annotations/geometry'

describe('annotation pixel coordinates', () => {
  it('round-trips a box between a y-down image and OpenLayers', () => {
    const bbox = [45, 37, 60, 29]
    const ring = mapRing({ bbox })
    expect(ring[0]).toEqual([45, -37])
    expect(ring.at(-1)).toEqual(ring[0])
    expect(pixelGeometry(ring, 200, 150, false)).toEqual({ bbox })
  })

  it('clamps edited polygon vertices to the image boundary', () => {
    const ring = [
      [-1, 2],
      [55.33333, -2],
      [300, -260],
      [-1, 2],
    ]
    expect(pixelGeometry(ring, 200, 150, true)).toEqual({
      polygon: [
        [0, 0],
        [55.333, 2],
        [200, 150],
      ],
    })
  })
})
