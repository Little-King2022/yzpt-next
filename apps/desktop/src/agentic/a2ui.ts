/**
 * Client side of A2UI v1.0 rendering against the trusted catalog. The server already validates
 * surfaces; the renderer re-checks component names and media URLs before anything is drawn.
 */
export const CATALOG = new Set([
  'Text',
  'Image',
  'Icon',
  'Row',
  'Column',
  'List',
  'Card',
  'Tabs',
  'Modal',
  'Divider',
  'Button',
  'TextField',
  'CheckBox',
  'ChoicePicker',
  'Slider',
  'DateTimeInput',
  'Metric',
  'DataTable',
  'EntityLink',
  'ClassicLink',
  'ClassicResultLink',
  'Badge',
  'BarChart',
])

export type Json = unknown
export interface Scope {
  model: Json
  /** JSON pointer of the current template item, for relative paths. */
  base: string
  index?: number
}

function unescape(part: string) {
  return part.replace(/~1/g, '/').replace(/~0/g, '~')
}
export function resolvePointer(scope: Scope, path: string): string {
  if (path.startsWith('/')) return path
  return `${scope.base.replace(/\/$/, '')}/${path}`
}
export function getPointer(model: Json, pointer: string): Json {
  if (pointer === '' || pointer === '/') return model
  let node: Json = model
  for (const raw of pointer.replace(/^\//, '').split('/')) {
    const part = unescape(raw)
    if (Array.isArray(node)) node = node[Number(part)]
    else if (node && typeof node === 'object') node = (node as Record<string, Json>)[part]
    else return undefined
  }
  return node
}
export function setPointer(model: Json, pointer: string, value: Json): Json {
  const parts = pointer.replace(/^\//, '').split('/').map(unescape)
  const root = model && typeof model === 'object' ? model : {}
  let node = root as Record<string, Json>
  for (const part of parts.slice(0, -1)) {
    const next = (node as Record<string, Json>)[part]
    if (!next || typeof next !== 'object')
      (node as Record<string, Json>)[part] = {} as Record<string, Json>
    node = (node as Record<string, Json>)[part] as Record<string, Json>
  }
  node[parts.at(-1)!] = value
  return root
}

function formatNumber(value: Json, args: Record<string, Json>) {
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value ?? '')
  const digits = typeof args.decimals === 'number' ? args.decimals : undefined
  return number.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits ?? 6,
  })
}

/** Resolve a dynamic value: literal, {"@path"}, or an allowed {"@call"}. */
export function resolveValue(value: Json, scope: Scope): Json {
  if (Array.isArray(value)) return value.map((item) => resolveValue(item, scope))
  if (!value || typeof value !== 'object') return value
  const record = value as Record<string, Json>
  if (typeof record['@path'] === 'string')
    return getPointer(scope.model, resolvePointer(scope, record['@path']))
  if (typeof record['@call'] === 'string') {
    const args = Object.fromEntries(
      Object.entries((record.args as Record<string, Json>) || {}).map(([k, v]) => [
        k,
        resolveValue(v, scope),
      ]),
    )
    switch (record['@call']) {
      case '@index':
        return scope.index ?? null
      case 'formatNumber':
        return formatNumber(args.value, args)
      case 'formatString':
        return String(args.value ?? args.template ?? '').replace(/\$\{([^}]+)\}/g, (_, path) =>
          String(getPointer(scope.model, resolvePointer(scope, path)) ?? ''),
        )
      case 'formatDate':
        return args.value ? new Date(String(args.value)).toLocaleString('zh-CN') : ''
      case 'pluralize':
        return String(args.value ?? '')
      case 'required':
        return args.value != null && args.value !== ''
      case 'numeric':
        return Number.isFinite(Number(args.value))
      case 'length':
        return String(args.value ?? '').length
      case 'not':
        return !args.value
      case 'and':
        return Object.values(args).every(Boolean)
      case 'or':
        return Object.values(args).some(Boolean)
      default:
        return null
    }
  }
  return Object.fromEntries(Object.entries(record).map(([k, v]) => [k, resolveValue(v, scope)]))
}

export function boundPath(value: Json, scope: Scope): string | null {
  if (value && typeof value === 'object' && typeof (value as Record<string, Json>)['@path'] === 'string')
    return resolvePointer(scope, (value as Record<string, string>)['@path'])
  return null
}

/** Only application media references and inline images; no remote URLs. */
export function mediaUrl(url: Json, backend: (path: string) => string): string | null {
  if (typeof url !== 'string') return null
  if (/^data:image\/(png|jpeg|webp|gif);base64,/.test(url)) return url
  const attachment = /^attachment:([A-Za-z0-9_-]{1,64})$/.exec(url)
  if (attachment) return backend(`/api/v1/agent/attachments/${attachment[1]}/preview.png?max_side=1024`)
  return null
}
