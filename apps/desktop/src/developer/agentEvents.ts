/** High-volume streaming fragments; hidden by default so lifecycle and tool events stay readable. */
export const STREAM_TYPES = new Set(['text.delta', 'ui.chunk', 'reasoning.delta', 'thinking.delta'])

const FIELDS = [
  'toolName',
  'tool_name',
  'name',
  'status',
  'error_code',
  'errorText',
  'message',
  'title',
  'summary',
]

/** One-line digest of an event payload: well-known fields first, then a truncated JSON. */
export function eventSummary(event: { type: string; payload: Record<string, unknown> }): string {
  const payload = event.payload || {}
  const parts: string[] = []
  for (const key of FIELDS) {
    const value = payload[key]
    if (typeof value === 'string' && value) parts.push(value)
    else if (typeof value === 'number' || typeof value === 'boolean') parts.push(`${key}=${value}`)
  }
  if (typeof payload.delta === 'string') parts.push(JSON.stringify(payload.delta))
  const text = parts.length ? parts.join(' · ') : JSON.stringify(payload)
  return text.length > 240 ? `${text.slice(0, 240)}…` : text
}
