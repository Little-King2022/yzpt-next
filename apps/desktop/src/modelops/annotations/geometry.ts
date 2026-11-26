import type { Coordinate } from 'ol/coordinate'
import { boundingExtent, intersects } from 'ol/extent'
import LineString from 'ol/geom/LineString'
import PointGeometry from 'ol/geom/Point'
import RBush from 'ol/structs/RBush'
import { createEditingStyle, type StyleFunction } from 'ol/style/Style'
import type Style from 'ol/style/Style'
import type { AnnotationObject, Geometry, GeometryEdit } from './api'

export const PALETTE = [
  '#14b8a6',
  '#f59e0b',
  '#818cf8',
  '#fb7185',
  '#38bdf8',
  '#a3e635',
  '#f472b6',
  '#c084fc',
]
export const classColor = (index: number) => PALETTE[index % PALETTE.length] ?? PALETTE[0]!

export function reviewClasses(saved: string[], requested?: string[], editable = true) {
  const mismatch = Boolean(
    saved.length &&
    requested &&
    (saved.length !== requested.length || saved.some((label) => !requested.includes(label))),
  )
  return { names: saved.length || !editable ? saved : (requested ?? []), mismatch }
}

export function clampMapPoint([x, y]: Coordinate, width: number, height: number): [number, number] {
  return [Math.max(0, Math.min(width, x!)), Math.max(-height, Math.min(0, y!))]
}

export function boundedSketchStyle(width: number, height: number): StyleFunction {
  const styles: Record<string, Style[]> = createEditingStyle()
  const clamp = (point: Coordinate) => clampMapPoint(point, width, height)
  // Draw renders separate cursor and guide features alongside the polygon or box.
  for (const type of ['Point', 'LineString']) {
    styles[type] = styles[type]!.map((style) => {
      const sketch = style.clone()
      sketch.setGeometry((feature) => {
        const geometry = feature.getGeometry()
        if (geometry instanceof PointGeometry)
          return new PointGeometry(clamp(geometry.getCoordinates()))
        if (geometry instanceof LineString)
          return new LineString(geometry.getCoordinates().map(clamp))
        return geometry
      })
      return sketch
    })
  }
  return (feature) => styles[feature.getGeometry()?.getType() ?? '']
}

export function mapRing(object: Pick<AnnotationObject, 'bbox' | 'polygon'>): Coordinate[] {
  const bbox = object.bbox
  const points = object.polygon?.length
    ? object.polygon
    : bbox?.length === 4 && [
        [bbox[0], bbox[1]],
        [bbox[0] + bbox[2], bbox[1]],
        [bbox[0] + bbox[2], bbox[1] + bbox[3]],
        [bbox[0], bbox[1] + bbox[3]],
      ]
  if (!points || !points.length) return []
  const ring = points.map(([x, y]) => [x!, -y!])
  ring.push([...ring[0]!])
  return ring
}

export function pixelGeometry(
  ring: Coordinate[],
  width: number,
  height: number,
  polygon: boolean,
): GeometryEdit {
  const points: [number, number][] = ring.slice(0, -1).map((point) => {
    const [x, y] = clampMapPoint(point, width, height)
    return [Number(x.toFixed(3)), Number((-y).toFixed(3))]
  })
  if (polygon) {
    const distinct = points.filter((point, i) => !samePoint(point, points[i - 1]))
    if (distinct.length > 1 && samePoint(distinct[0], distinct.at(-1))) distinct.pop()
    return { polygon: distinct }
  }
  const xs = points.map(([x]) => x)
  const ys = points.map(([, y]) => y)
  const left = Math.min(...xs)
  const top = Math.min(...ys)
  return { bbox: [left, top, Math.max(...xs) - left, Math.max(...ys) - top] }
}

type Point = [number, number]
const samePoint = (a?: Point, b?: Point) => !!a && !!b && a[0] === b[0] && a[1] === b[1]
const turn = (a: Point, b: Point, c: Point) =>
  Math.sign((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))

function simplePolygon(points: Point[]) {
  if (points.length < 3 || points.length > 12000) return false
  const edges = points.map((from, index) => {
    const to = points[(index + 1) % points.length]!
    return { from, to, index, extent: boundingExtent([from, to]) }
  })
  const area = edges.reduce((sum, { from, to }) => sum + from[0] * to[1] - from[1] * to[0], 0)
  if (area === 0) return false
  const index = new RBush<(typeof edges)[number]>()
  for (const edge of edges) {
    const { from, to } = edge
    const crossing = index.forEachInExtent(edge.extent, (other) => {
      const gap = edge.index - other.index
      if (gap === 1 || gap === edges.length - 1 || !intersects(edge.extent, other.extent))
        return false
      return (
        turn(from, to, other.from) * turn(from, to, other.to) <= 0 &&
        turn(other.from, other.to, from) * turn(other.from, other.to, to) <= 0
      )
    })
    if (crossing) return false
    index.insert(edge.extent, edge)
  }
  return true
}

export function draftObjectIssue(
  object: Pick<AnnotationObject, 'class_id' | 'bbox' | 'polygon' | 'has_mask'>,
  classCount: number,
  geometry: Geometry,
  width: number,
  height: number,
) {
  if (!Number.isInteger(object.class_id) || object.class_id < 0 || object.class_id >= classCount)
    return 'annotationUnassignedClass'
  if (geometry === 'class') return
  const outside = ([x, y]: Point) => x < 0 || x > width || y < 0 || y > height
  if (object.polygon) {
    if (object.polygon.some((point) => point.length !== 2 || !point.every(Number.isFinite)))
      return 'invalid_polygon'
    const points: Point[] = object.polygon.map(([x, y]) => [x!, y!])
    if (!simplePolygon(points)) return 'invalid_polygon'
    if (points.some(outside)) return 'out_of_bounds'
    return
  }
  if (geometry === 'polygon' && !object.has_mask) return 'invalid_polygon'
  const [x, y, w, h] = object.bbox ?? []
  if (x === undefined || y === undefined || w === undefined || h === undefined || w <= 0 || h <= 0)
    return 'invalid_box'
  if (outside([x, y]) || outside([x + w, y + h])) return 'out_of_bounds'
}
