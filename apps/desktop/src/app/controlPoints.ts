export interface ControlPoint {
  id: string
  src_x: number
  src_y: number
  dst_x: number
  dst_y: number
}
export const pointColumns = ['id', 'src_x', 'src_y', 'dst_x', 'dst_y'] as const
export function parsePoints(csv: string): ControlPoint[] {
  const lines = csv
    .replace(/^\uFEFF/, '')
    .trim()
    .split(/\r?\n/)
  if (lines.shift() !== pointColumns.join(',')) throw new Error('invalid_csv')
  const ids = new Set<string>()
  return lines.filter(Boolean).map((line) => {
    const values = line.split(',')
    if (
      values.length !== 5 ||
      !values[0] ||
      ids.has(values[0]) ||
      values.slice(1).some((value) => !value.trim() || !Number.isFinite(Number(value)))
    )
      throw new Error('invalid_csv')
    ids.add(values[0])
    return {
      id: values[0],
      src_x: Number(values[1]),
      src_y: Number(values[2]),
      dst_x: Number(values[3]),
      dst_y: Number(values[4]),
    }
  })
}
export function pointsCsv(points: ControlPoint[]) {
  return [
    pointColumns.join(','),
    ...points.map((point) => pointColumns.map((key) => point[key]).join(',')),
  ].join('\r\n')
}
