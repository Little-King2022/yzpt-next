// SPDX-License-Identifier: AGPL-3.0-only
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
  /** Unit vector across rows (rows increase), pointing to the third click. */
  v: number[]
  length: number
  width: number
}

/** Interpret three clicks: origin, a point along the first row, and a point giving the block width. */
export function gridFrame(points: number[][]): GridFrame | null {
  if (points.length < 3) return null
  const [a, b, c] = points
  const dx = b[0] - a[0],
    dy = b[1] - a[1],
    length = Math.hypot(dx, dy)
  if (length < 1e-9) return null
  const u = [dx / length, dy / length]
  const normal = [-u[1], u[0]]
  const offset = (c[0] - a[0]) * normal[0] + (c[1] - a[1]) * normal[1]
  if (Math.abs(offset) < 1e-9) return null
  const sign = Math.sign(offset)
  return {
    origin: a.slice(),
    u,
    v: [normal[0] * sign, normal[1] * sign],
    length,
    width: Math.abs(offset),
  }
}

/**
 * Split the frame into rows × columns of equal plots separated by gaps (gaps in metres,
 * converted with metresPerUnit). Cells come back in plot numbering order.
 */
export function gridCells(frame: GridFrame, settings: GridSettings, metresPerUnit: number) {
  const rows = Math.floor(settings.rows),
    columns = Math.floor(settings.columns)
  if (rows < 1 || columns < 1 || metresPerUnit <= 0)
    return { cells: [] as GridCell[], plotLength: 0, plotWidth: 0 }
  const columnGap = settings.columnGap / metresPerUnit,
    rowGap = settings.rowGap / metresPerUnit
  const plotLength = (frame.length - (columns - 1) * columnGap) / columns
  const plotWidth = (frame.width - (rows - 1) * rowGap) / rows
  if (plotLength <= 0 || plotWidth <= 0)
    return { cells: [] as GridCell[], plotLength: 0, plotWidth: 0 }
  const at = (along: number, across: number) => [
    frame.origin[0] + frame.u[0] * along + frame.v[0] * across,
    frame.origin[1] + frame.u[1] * along + frame.v[1] * across,
  ]
  const cells: GridCell[] = []
  for (let row = 0; row < rows; row++) {
    const order = Array.from({ length: columns }, (_, index) => index)
    if (settings.order === 'serpentine' && row % 2 === 1) order.reverse()
    for (const col of order) {
      const along = col * (plotLength + columnGap),
        across = row * (plotWidth + rowGap)
      cells.push({
        row: row + 1,
        col: col + 1,
        ring: [
          at(along, across),
          at(along + plotLength, across),
          at(along + plotLength, across + plotWidth),
          at(along, across + plotWidth),
          at(along, across),
        ],
      })
    }
  }
  return {
    cells,
    plotLength: plotLength * metresPerUnit,
    plotWidth: plotWidth * metresPerUnit,
  }
}
