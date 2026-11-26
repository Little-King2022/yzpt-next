import type { Coordinate } from 'ol/coordinate'
import type { AnnotationObject, GeometryEdit } from './api'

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
  const points: [number, number][] = ring
    .slice(0, -1)
    .map(([x, y]) => [
      Math.max(0, Math.min(width, Number(x!.toFixed(3)))),
      Math.max(0, Math.min(height, Number((-y!).toFixed(3)))),
    ])
  if (polygon) return { polygon: points }
  const xs = points.map(([x]) => x)
  const ys = points.map(([, y]) => y)
  const left = Math.min(...xs)
  const top = Math.min(...ys)
  return { bbox: [left, top, Math.max(...xs) - left, Math.max(...ys) - top] }
}
