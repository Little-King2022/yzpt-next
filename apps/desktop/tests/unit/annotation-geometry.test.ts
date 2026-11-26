import { describe, expect, it } from 'vitest'
import Feature from 'ol/Feature'
import LineString from 'ol/geom/LineString'
import Point from 'ol/geom/Point'
import {
  boundedSketchStyle,
  clampMapPoint,
  draftObjectIssue,
  mapRing,
  pixelGeometry,
  reviewClasses,
} from '../../src/modelops/annotations/geometry'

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

  it('clamps sketch vertices and normalizes boxes at the image edge', () => {
    expect(clampMapPoint([420, -550], 366, 491)).toEqual([366, -491])
    expect(clampMapPoint([-20, 1], 366, 491)).toEqual([0, 0])
    const ring = mapRing({ bbox: [356, 480, 60, 40] })
    expect(pixelGeometry(ring, 366, 491, false)).toEqual({ bbox: [356, 480, 10, 11] })
  })

  it('renders the draft cursor and polygon guide at the clipped position', () => {
    const style = boundedSketchStyle(366, 491)
    const point = new Feature(new Point([420, -550]))
    const guide = new Feature(
      new LineString([
        [15, -18],
        [400, -200],
        [-8, 3],
      ]),
    )
    expect(
      ([style(point, 1)].flat()[0]!.getGeometryFunction()(point) as Point).getCoordinates(),
    ).toEqual([366, -491])
    expect(
      ([style(guide, 1)].flat()[0]!.getGeometryFunction()(guide) as LineString).getCoordinates(),
    ).toEqual([
      [15, -18],
      [366, -200],
      [0, 0],
    ])
  })

  it('flags a polygon collapsed by clamping and an unassigned object', () => {
    const ring = mapRing({
      polygon: [
        [400, 40],
        [410, 70],
        [440, 40],
      ],
    })
    const clamped = pixelGeometry(ring, 366, 491, true)
    const object = { ...clamped, class_id: 0, has_mask: false }
    expect(draftObjectIssue(object, 1, 'polygon', 366, 491)).toBe('invalid_polygon')
    expect(draftObjectIssue(object, 0, 'polygon', 366, 491)).toBe('annotationUnassignedClass')
    expect(
      draftObjectIssue({ ...object, bbox: [366, 4, 0, 8], polygon: null }, 1, 'box', 366, 491),
    ).toBe('invalid_box')
  })

  it('flags a self-crossing edit and accepts a valid polygon clamped against a corner', () => {
    const object = { class_id: 0, has_mask: false }
    const crossed = pixelGeometry(
      mapRing({
        polygon: [
          [1, 1],
          [13, 13],
          [1, 13],
          [9, 1],
        ],
      }),
      366,
      491,
      true,
    )
    expect(draftObjectIssue({ ...object, ...crossed }, 1, 'polygon', 366, 491)).toBe(
      'invalid_polygon',
    )
    const throughCorner = mapRing({
      polygon: [
        [-5, -5],
        [0, -10],
        [13, 13],
        [-5, 15],
      ],
    })
    const clipped = pixelGeometry(throughCorner, 366, 491, true)
    expect(clipped.polygon).toEqual([
      [0, 0],
      [13, 13],
      [0, 15],
    ])
    expect(draftObjectIssue({ ...object, ...clipped }, 1, 'polygon', 366, 491)).toBeUndefined()
  })
})

describe('annotation review classes', () => {
  it('adopts spec names on a classless head and preserves historical classless revisions', () => {
    expect(reviewClasses([], ['穗', '叶'])).toEqual({ names: ['穗', '叶'], mismatch: false })
    expect(reviewClasses([], ['穗', '叶'], false)).toEqual({ names: [], mismatch: false })
    expect(reviewClasses([])).toEqual({ names: [], mismatch: false })
  })

  it('keeps saved class indices while detecting changed membership', () => {
    expect(reviewClasses(['叶', '穗'], ['穗', '叶'])).toEqual({
      names: ['叶', '穗'],
      mismatch: false,
    })
    expect(reviewClasses(['穗'], ['叶'])).toEqual({ names: ['穗'], mismatch: true })
  })
})
