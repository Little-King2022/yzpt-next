// SPDX-License-Identifier: AGPL-3.0-only
export function rotatedRectangleRing(points: number[][]): number[][] | null {
  if (points.length < 3) return null
  const [a, b, c] = points
  const dx = b[0] - a[0],
    dy = b[1] - a[1],
    length = Math.hypot(dx, dy)
  if (length < 1e-8) return null
  const offset = ((c[0] - a[0]) * -dy + (c[1] - a[1]) * dx) / length
  if (Math.abs(offset) < 1e-8) return null
  const sx = (-dy / length) * offset,
    sy = (dx / length) * offset
  return [a.slice(), b.slice(), [b[0] + sx, b[1] + sy], [a[0] + sx, a[1] + sy], a.slice()]
}
