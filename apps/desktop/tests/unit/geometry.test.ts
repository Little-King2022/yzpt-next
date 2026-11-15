// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from 'vitest'
import { rotatedRectangleRing } from '../../src/map/geometry'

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
