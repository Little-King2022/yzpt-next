import { describe, expect, it } from 'vitest'
import { rotatedRectangleRing } from '../../src/map/geometry'
import { gridCells, gridFrame, gridFrameRing } from '../../src/map/grid'
import type { GridSettings } from '../../src/stores/workbench'

describe('three-point rotated rectangle', () => {
  it.each([
    [7, 1],
    [-1, 9],
  ])('preserves the baseline and projects signed width %j %j', (x, y) => {
    const ring = rotatedRectangleRing([
      [0, 0],
      [4, 3],
      [x, y],
    ])!
    expect(ring).toHaveLength(5)
    expect(ring[0]).toEqual(ring[4])
    const edges = ring
      .slice(0, 4)
      .map((point, i) => [ring[i + 1][0] - point[0], ring[i + 1][1] - point[1]])
    edges.forEach((edge, i) =>
      expect(edge[0] * edges[(i + 1) % 4][0] + edge[1] * edges[(i + 1) % 4][1]).toBeCloseTo(0),
    )
  })
  it('rejects unfinished and degenerate drawings', () => {
    expect(
      rotatedRectangleRing([
        [0, 0],
        [4, 3],
      ]),
    ).toBeNull()
    expect(
      rotatedRectangleRing([
        [0, 0],
        [0, 0],
        [3, 4],
      ]),
    ).toBeNull()
    expect(
      rotatedRectangleRing([
        [0, 0],
        [4, 3],
        [8, 6],
      ]),
    ).toBeNull()
  })
})

describe('grid plots', () => {
  const settings: GridSettings = {
    shape: 'rectangle',
    rows: 2,
    columns: 3,
    rowGap: 1,
    columnGap: 0.5,
    order: 'row',
    boundaryInset: 0,
    plotInset: 0,
    rotation: 0,
    offsetX: 0,
    offsetY: 0,
    scaleX: 100,
    scaleY: 100,
    skewX: 0,
    skewY: 0,
  }
  const center = (ring: number[][]) => [0, 1].map((i) => (ring[0][i] + ring[2][i]) / 2)
  const distanceToLine = (p: number[], a: number[], b: number[]) =>
    Math.abs((b[0] - a[0]) * (a[1] - p[1]) - (a[0] - p[0]) * (b[1] - a[1])) /
    Math.hypot(b[0] - a[0], b[1] - a[1])
  it('fills the framed block with equal plots and gaps', () => {
    const frame = gridFrame([
      [0, 0],
      [10, 0],
      [3, 7],
    ])!
    expect(frame.width).toBeCloseTo(7)
    const { cells, plotLength, plotWidth } = gridCells(frame, settings, 1)
    expect(cells).toHaveLength(6)
    expect(plotLength).toBeCloseTo((10 - 2 * 0.5) / 3)
    expect(plotWidth).toBeCloseTo((7 - 1) / 2)
    expect(cells[0].ring[0]).toEqual([0, 0])
    expect(cells.at(-1)!.ring[2][0]).toBeCloseTo(10)
    expect(cells.at(-1)!.ring[2][1]).toBeCloseTo(7)
  })
  it('numbers serpentine rows in alternating directions', () => {
    const frame = gridFrame([
      [0, 0],
      [0, 9],
      [-4, 0],
    ])!
    const { cells } = gridCells(frame, { ...settings, order: 'serpentine' }, 1)
    expect(cells.map((cell) => `${cell.row}-${cell.col}`)).toEqual([
      '1-1',
      '1-2',
      '1-3',
      '2-3',
      '2-2',
      '2-1',
    ])
    expect(cells[3].ring[0][0]).toBeLessThan(0)
  })
  it('converts metre gaps with the projection scale and rejects impossible layouts', () => {
    const frame = gridFrame([
      [0, 0],
      [20, 0],
      [0, 10],
    ])!
    expect(gridCells(frame, { ...settings, columnGap: 5 }, 0.5).plotLength).toBeCloseTo(0)
    expect(gridCells(frame, { ...settings, columnGap: 30 }, 1).cells).toHaveLength(0)
    expect(
      gridFrame([
        [0, 0],
        [5, 0],
        [9, 0],
      ]),
    ).toBeNull()
  })
  it.each([7, -7])('preserves all three consecutive parallelogram corners (side %s)', (y) => {
    const frame = gridFrame(
      [
        [0, 0],
        [10, 0],
        [13, y],
      ],
      'parallelogram',
    )!
    const ring = gridFrameRing(frame)
    expect(ring[2][0]).toBeCloseTo(13)
    expect(ring[2][1]).toBeCloseTo(y)
    expect(ring[3][0]).toBeCloseTo(3)
    const result = gridCells(frame, { ...settings, rowGap: 0, columnGap: 0 }, 1)
    expect(result.cells).toHaveLength(6)
    expect(result.cells[5].ring[2][0]).toBeCloseTo(13)
    expect(result.cells[5].ring[2][1]).toBeCloseTo(y)
  })
  it.each([1, -1])(
    'offsets all four slanted boundary edges by signed ground metres (%s)',
    (sign) => {
      const frame = gridFrame(
        [
          [0, 0],
          [20, 0],
          [26, 8],
        ],
        'parallelogram',
      )!
      const result = gridCells(
        frame,
        { ...settings, boundaryInset: sign, rowGap: 0, columnGap: 0 },
        0.5,
      )
      const original = gridFrameRing(frame)
      for (let i = 0; i < 4; i++)
        expect(distanceToLine(result.boundary[i], original[i], original[i + 1]) * 0.5).toBeCloseTo(
          1,
        )
      expect(result.boundary[0][1] * sign).toBeGreaterThan(0)
      expect(result.cells[0].ring[0][0]).toBeCloseTo(result.boundary[0][0])
    },
  )
  it('keeps row and column gaps perpendicular to oblique edges', () => {
    const frame = gridFrame(
      [
        [0, 0],
        [20, 0],
        [26, 8],
      ],
      'parallelogram',
    )!
    const result = gridCells(frame, settings, 0.5)
    const first = result.cells[0].ring,
      nextCol = result.cells[1].ring,
      nextRow = result.cells[3].ring
    expect(distanceToLine(nextCol[0], first[1], first[2]) * 0.5).toBeCloseTo(0.5)
    expect(distanceToLine(nextRow[0], first[2], first[3]) * 0.5).toBeCloseTo(1)
  })
  it.each([0.2, -0.2])(
    'resizes plots around unchanged centers using perpendicular insets (%s)',
    (inset) => {
      const frame = gridFrame(
        [
          [0, 0],
          [20, 0],
          [26, 8],
        ],
        'parallelogram',
      )!
      const before = gridCells(frame, settings, 0.5)
      const after = gridCells(frame, { ...settings, plotInset: inset }, 0.5)
      before.cells.forEach((cell, i) => {
        const ring = after.cells[i].ring
        center(ring).forEach((value, axis) => expect(value).toBeCloseTo(center(cell.ring)[axis]))
        for (let edge = 0; edge < 4; edge++)
          expect(
            distanceToLine(ring[edge], cell.ring[edge], cell.ring[edge + 1]) * 0.5,
          ).toBeCloseTo(Math.abs(inset))
      })
      expect(after.plotLength - before.plotLength).toBeCloseTo((-2 * inset) / 0.8)
    },
  )
  it('applies local scale, simultaneous shear, world rotation, then ground translation', () => {
    const frame = gridFrame([
      [0, 0],
      [0, 20],
      [-8, 20],
    ])!
    const base = { ...settings, rows: 1, columns: 1 }
    const result = gridCells(
      frame,
      { ...base, scaleX: 50, scaleY: 200, skewX: 45, rotation: 90, offsetX: 2, offsetY: -3 },
      0.5,
    )
    // First vertex relative to center: local (-10,-4) -> scale (-5,-8)
    // -> shear (-13,-8) -> map (8,-13) -> rotate (13,8).
    expect(result.cells[0].ring[0][0]).toBeCloseTo(-4 + 13 + 4)
    expect(result.cells[0].ring[0][1]).toBeCloseTo(10 + 8 - 6)
    expect(center(result.cells[0].ring)).toEqual([0, 4])
  })
  it('rotates each plot around its own center, preserving numbering and edge lengths', () => {
    const frame = gridFrame([
      [0, 0],
      [20, 0],
      [0, 10],
    ])!
    const before = gridCells(frame, settings, 1)
    const after = gridCells(frame, { ...settings, rotation: 90 }, 1)
    after.cells.forEach((cell, i) => {
      center(cell.ring).forEach((value, axis) =>
        expect(value).toBeCloseTo(center(before.cells[i].ring)[axis]),
      )
      expect(cell.row).toBe(before.cells[i].row)
      expect(cell.col).toBe(before.cells[i].col)
    })
    expect(after.plotLength).toBeCloseTo(before.plotLength)
    expect(after.plotWidth).toBeCloseTo(before.plotWidth)
  })
  it.each([
    { boundaryInset: 10 },
    { plotInset: 10 },
    { scaleX: 0 },
    { scaleY: -1 },
    { skewX: 45, skewY: 45 },
    { skewX: 60, skewY: 60 },
    { rowGap: -1 },
    { columns: 1000 },
    { rows: 1.5 },
    { offsetY: NaN },
    { rotation: Infinity },
    { offsetX: 1e30 },
    { scaleX: 1e-30 },
  ])('rejects unusable geometry without keeping stale cells: %j', (change) => {
    const frame = gridFrame([
      [0, 0],
      [20, 0],
      [0, 10],
    ])!
    const result = gridCells(frame, { ...settings, ...change }, 1)
    expect(result.cells).toEqual([])
    expect(result.error).toBeTruthy()
    expect(result.plotLength).toBe(0)
  })
})
