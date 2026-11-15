// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from 'vitest'
import { rotatedRectangleRing } from '../../src/map/geometry'
import { gridCells, gridFrame } from '../../src/map/grid'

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
  const settings = { rows: 2, columns: 3, rowGap: 1, columnGap: 0.5, order: 'row' as const }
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
})
