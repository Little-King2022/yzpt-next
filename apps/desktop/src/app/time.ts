// SPDX-License-Identifier: AGPL-3.0-only
const parse = (value: unknown) => {
  if (!value) return null
  const date = new Date(String(value))
  return Number.isNaN(date.getTime()) ? null : date
}
export function formatDate(value: unknown) {
  const date = parse(value)
  return date
    ? new Intl.DateTimeFormat('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
      }).format(date)
    : '—'
}
export function shortDate(value: unknown) {
  const date = parse(value)
  if (!date) return '—'
  return `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}
export function isoDay(value: unknown) {
  const date = parse(value) || new Date()
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}
/** Whole days between two dates, rounded to calendar days. */
export function daysBetween(from: unknown, to: unknown) {
  const a = parse(from),
    b = parse(to)
  if (!a || !b) return null
  const day = 86400000
  return Math.round(
    (Date.UTC(b.getFullYear(), b.getMonth(), b.getDate()) -
      Date.UTC(a.getFullYear(), a.getMonth(), a.getDate())) /
      day,
  )
}
