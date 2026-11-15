// SPDX-License-Identifier: AGPL-3.0-only
export function formatDate(value: string | undefined) {
  return value
    ? new Intl.DateTimeFormat('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
      }).format(new Date(value))
    : '—'
}
