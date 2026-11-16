import type { GridSettings } from '../stores/workbench'

export interface GridCell {
  row: number
  col: number
  ring: number[][]
}
export interface GridFrame {
  origin: number[]
  /** Unit vector along a row (columns increase). */
  u: number[]
  /** Unit vector along the side of the block (rows increase). */
  v: number[]
  length: number
  width: number
}
export type GridError = 'gridInvalidParameters' | 'gridNoSpace' | 'gridInvalidTransform'
const epsilon = 1e-9

/** Rectangle: baseline + signed width. Parallelogram: three consecutive vertices. */
export function gridFrame(
  points: number[][],
  shape: GridSettings['shape'] = 'rectangle',
): GridFrame | null {
  if (
    points.length < 3 ||
    points.slice(0, 3).some((p) => p.length < 2 || !Number.isFinite(p[0]) || !Number.isFinite(p[1]))
  )
    return null
  const [a, b, c] = points
  const dx = b[0] - a[0],
    dy = b[1] - a[1],
    length = Math.hypot(dx, dy)
  if (length < epsilon) return null
  const u = [dx / length, dy / length],
    normal = [-u[1], u[0]]
  const offset = (c[0] - a[0]) * normal[0] + (c[1] - a[1]) * normal[1]
  if (Math.abs(offset) < epsilon) return null
  const side =
    shape === 'parallelogram' ? [c[0] - b[0], c[1] - b[1]] : normal.map((value) => value * offset)
  const width = Math.hypot(...side),
    v = side.map((value) => value / width)
  if (Math.abs(u[0] * v[1] - u[1] * v[0]) < epsilon) return null
  return { origin: a.slice(0, 2), u, v, length, width }
}

export function gridFrameRing(frame: GridFrame): number[][] {
  const at = (x: number, y: number) => [
    frame.origin[0] + frame.u[0] * x + frame.v[0] * y,
    frame.origin[1] + frame.u[1] * x + frame.v[1] * y,
  ]
  return [
    at(0, 0),
    at(frame.length, 0),
    at(frame.length, frame.width),
    at(0, frame.width),
    at(0, 0),
  ]
}

/** All distances are ground metres. Insets/gaps are perpendicular to the relevant edges. */
export function gridCells(frame: GridFrame, settings: GridSettings, metresPerUnit: number) {
  const invalid = (error: GridError) => ({
    cells: [] as GridCell[],
    plotLength: 0,
    plotWidth: 0,
    boundary: [] as number[][],
    error,
  })
  const values = [
    settings.rows,
    settings.columns,
    settings.rowGap,
    settings.columnGap,
    settings.boundaryInset,
    settings.plotInset,
    settings.rotation,
    settings.offsetX,
    settings.offsetY,
    settings.scaleX,
    settings.scaleY,
    settings.skewX,
    settings.skewY,
    metresPerUnit,
  ]
  if (
    values.some((value) => !Number.isFinite(value)) ||
    !Number.isInteger(settings.rows) ||
    !Number.isInteger(settings.columns) ||
    settings.rows < 1 ||
    settings.rows > 100 ||
    settings.columns < 1 ||
    settings.columns > 100 ||
    settings.rowGap < 0 ||
    settings.columnGap < 0 ||
    metresPerUnit <= 0
  )
    return invalid('gridInvalidParameters')
  const { rows, columns } = settings
  const cross = frame.u[0] * frame.v[1] - frame.u[1] * frame.v[0],
    sine = Math.abs(cross)
  if (!Number.isFinite(sine) || sine < epsilon) return invalid('gridInvalidParameters')
  // Moving each slanted edge by d moves the corner d/sin(theta) along both sides.
  const inset = settings.boundaryInset / metresPerUnit / sine
  const adjusted: GridFrame = {
    ...frame,
    origin: frame.origin.map((value, i) => value + (frame.u[i] + frame.v[i]) * inset),
    length: frame.length - 2 * inset,
    width: frame.width - 2 * inset,
  }
  const columnGap = settings.columnGap / metresPerUnit / sine,
    rowGap = settings.rowGap / metresPerUnit / sine
  const cellLength = (adjusted.length - (columns - 1) * columnGap) / columns,
    cellWidth = (adjusted.width - (rows - 1) * rowGap) / rows
  const plotInset = settings.plotInset / metresPerUnit / sine
  const plotLength = cellLength - 2 * plotInset,
    plotWidth = cellWidth - 2 * plotInset
  if (
    Math.min(adjusted.length, adjusted.width, cellLength, cellWidth, plotLength, plotWidth) <=
    epsilon
  )
    return invalid('gridNoSpace')
  const angle = (settings.rotation * Math.PI) / 180,
    skewX = Math.tan((settings.skewX * Math.PI) / 180),
    skewY = Math.tan((settings.skewY * Math.PI) / 180),
    scaleX = settings.scaleX / 100,
    scaleY = settings.scaleY / 100
  if (
    scaleX <= 0 ||
    scaleY <= 0 ||
    Math.abs(settings.skewX) >= 89 ||
    Math.abs(settings.skewY) >= 89 ||
    1 - skewX * skewY <= epsilon
  )
    return invalid('gridInvalidTransform')
  // Local Cartesian axes: X follows the baseline; Y points toward the next row.
  const normal = [-frame.u[1] * Math.sign(cross), frame.u[0] * Math.sign(cross)]
  const transform = (dx: number, dy: number) => {
    const x = (dx * frame.u[0] + dy * frame.u[1]) * scaleX,
      y = (dx * normal[0] + dy * normal[1]) * scaleY
    const shearedX = x + skewX * y,
      shearedY = skewY * x + y
    const mapX = frame.u[0] * shearedX + normal[0] * shearedY,
      mapY = frame.u[1] * shearedX + normal[1] * shearedY
    return [
      mapX * Math.cos(angle) - mapY * Math.sin(angle),
      mapX * Math.sin(angle) + mapY * Math.cos(angle),
    ]
  }
  const at = (along: number, across: number) => [
    adjusted.origin[0] + frame.u[0] * along + frame.v[0] * across,
    adjusted.origin[1] + frame.u[1] * along + frame.v[1] * across,
  ]
  const cells: GridCell[] = []
  for (let row = 0; row < rows; row++) {
    const order = Array.from({ length: columns }, (_, index) => index)
    if (settings.order === 'serpentine' && row % 2 === 1) order.reverse()
    for (const col of order) {
      const center = at(
        col * (cellLength + columnGap) + cellLength / 2,
        row * (cellWidth + rowGap) + cellWidth / 2,
      )
      const ring = [
        [-1, -1],
        [1, -1],
        [1, 1],
        [-1, 1],
      ].map(([x, y]) => {
        const delta = transform(
          (frame.u[0] * x * plotLength + frame.v[0] * y * plotWidth) / 2,
          (frame.u[1] * x * plotLength + frame.v[1] * y * plotWidth) / 2,
        )
        return [
          center[0] + delta[0] + settings.offsetX / metresPerUnit,
          center[1] + delta[1] + settings.offsetY / metresPerUnit,
        ]
      })
      if (ring.some((p) => p.some((value) => !Number.isFinite(value))))
        return invalid('gridInvalidTransform')
      const edgeX = [ring[1][0] - ring[0][0], ring[1][1] - ring[0][1]],
        edgeY = [ring[3][0] - ring[0][0], ring[3][1] - ring[0][1]]
      const area = Math.abs(edgeX[0] * edgeY[1] - edgeX[1] * edgeY[0])
      if (!Number.isFinite(area) || area <= epsilon * epsilon)
        return invalid('gridInvalidTransform')
      ring.push(ring[0].slice())
      cells.push({ row: row + 1, col: col + 1, ring })
    }
  }
  const ring = cells[0].ring
  return {
    cells,
    plotLength: Math.hypot(ring[1][0] - ring[0][0], ring[1][1] - ring[0][1]) * metresPerUnit,
    plotWidth: Math.hypot(ring[3][0] - ring[0][0], ring[3][1] - ring[0][1]) * metresPerUnit,
    boundary: gridFrameRing(adjusted),
    error: '' as const,
  }
}
