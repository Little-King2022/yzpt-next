import createClient from 'openapi-fetch'
import type { paths, components } from './schema'
import { t } from '../app/i18n'
import { createSharedEventStreams } from './sharedEventStreams'

let credentials = { baseUrl: '', token: '' }
/**
 * Global (home) conversations stay usable while a project is open. Requests that touch one carry
 * `X-Agent-Scope: home`, so the backend routes them to the home runtime instead of the project's.
 * Model-workshop conversations (CV Model Ops Agent) carry `X-Agent-Scope: modelops` likewise.
 */
export type AgentScope = 'home' | 'modelops'
export const homeScope = { sessions: new Set<string>(), runs: new Set<string>() }
export const modelopsScope = { sessions: new Set<string>(), runs: new Set<string>() }
export const SCOPE_HEADER = 'X-Agent-Scope'
export const BOT_MAIN_SESSION_ID = 'bot-main'
const SCOPED_PATH = /^\/api\/v1\/agent\/(runs|sessions)\/([^/:?]+)/
export function scopeHeaders(path: string): Record<string, string> {
  const match = SCOPED_PATH.exec(path.split('?')[0])
  if (!match) return {}
  const id = decodeURIComponent(match[2])
  const kind = match[1] === 'runs' ? 'runs' : 'sessions'
  if ((kind === 'sessions' && id === BOT_MAIN_SESSION_ID) || homeScope[kind].has(id))
    return { [SCOPE_HEADER]: 'home' }
  if (modelopsScope[kind].has(id)) return { [SCOPE_HEADER]: 'modelops' }
  return {}
}
export const scopeHeader = (scope: AgentScope | null | undefined): Record<string, string> =>
  scope ? { [SCOPE_HEADER]: scope } : {}
let client = createClient<paths>({ fetch: backendFetch })
async function backendFetch(input: RequestInfo | URL, init?: RequestInit) {
  // Keep request construction errors distinct from a failed connection.
  const current = await window.yzpt.backend()
  credentials = current
  const request =
    input instanceof Request
      ? new Request(input, init)
      : new Request(new URL(String(input), current.baseUrl), init)
  const url = new URL(request.url)
  // Request.body is a ReadableStream. Passing the Request as RequestInit while changing its
  // URL turns buffered JSON into a streaming upload, which Chromium refuses over our HTTP/1
  // loopback server (ERR_ALPN_NEGOTIATION_FAILED). API bodies contain paths/parameters only.
  const body = request.body === null ? undefined : await request.arrayBuffer()
  const target = new Request(current.baseUrl + url.pathname + url.search, {
    method: request.method,
    headers: request.headers,
    body,
    signal: request.signal,
    cache: request.cache,
    credentials: request.credentials,
    mode: request.mode,
    redirect: request.redirect,
    referrer: request.referrer,
    referrerPolicy: request.referrerPolicy,
    integrity: request.integrity,
    keepalive: request.keepalive,
  })
  target.headers.set('Authorization', `Bearer ${current.token}`)
  for (const [key, value] of Object.entries(scopeHeaders(url.pathname)))
    if (!target.headers.has(key)) target.headers.set(key, value)
  try {
    // A reloaded module or a surviving map can still hold the previous port/token.
    // Resolve the current backend BEFORE sending, including for writes: never retry a mutation.
    return await fetch(target)
  } catch (error) {
    if (target.signal.aborted) throw error
    console.error('Backend request failed', target.method, url.pathname, error)
    throw new Error(t('offline'), { cause: error })
  }
}
export const api = () => client
export async function connect() {
  credentials = await window.yzpt.backend()
  client = createClient<paths>({
    baseUrl: credentials.baseUrl,
    headers: { Authorization: `Bearer ${credentials.token}` },
    fetch: backendFetch,
  })
  client.use({
    async onRequest({ request }) {
      const url = new URL(request.url)
      let scope = scopeHeaders(url.pathname)[SCOPE_HEADER]
      if (!scope && request.method === 'POST' && url.pathname === '/api/v1/agent/runs') {
        try {
          const body = (await request.clone().json()) as {
            conversation_id?: string | null
            task_id?: string | null
          }
          if (
            body.conversation_id &&
            (body.conversation_id === BOT_MAIN_SESSION_ID || homeScope.sessions.has(body.conversation_id))
          )
            scope = 'home'
          else if (body.task_id || (body.conversation_id && modelopsScope.sessions.has(body.conversation_id)))
            scope = 'modelops'
        } catch {
          // Not a JSON body; nothing to scope.
        }
      }
      if (scope) request.headers.set(SCOPE_HEADER, scope)
      return request
    },
  })
}
export function unwrap<T>(result: { data?: T; error?: unknown }): T {
  if (result.error || result.data === undefined) {
    const error = result.error as Partial<components['schemas']['Problem']> | undefined
    throw Object.assign(new Error(error?.title || '操作失败'), { code: error?.code })
  }
  return result.data
}
/** For 204 No Content endpoints: fail only on an error, not on a missing body. */
export function ensureOk(result: { error?: unknown }): void {
  if (result.error) {
    const error = result.error as Partial<components['schemas']['Problem']>
    throw Object.assign(new Error(error?.title || '操作失败'), { code: error?.code })
  }
}
export function backendUrl(path: string) {
  return credentials.baseUrl + path
}
export function authorizedFetch(path: string, init: RequestInit = {}) {
  return backendFetch(path, {
    ...init,
    headers: {
      ...init.headers,
      ...scopeHeaders(path),
      Authorization: `Bearer ${credentials.token}`,
    },
  })
}
export const eventStream = createSharedEventStreams(readEventStream)

async function readEventStream(
  onEvent: (event: { id: string; event: string; data: unknown }) => void,
  signal: AbortSignal,
  initialSequence = '0',
  path = '/api/v1/events',
  scope?: AgentScope,
) {
  let sequence = initialSequence
  while (!signal.aborted) {
    try {
      const response = await authorizedFetch(path, {
        headers: { 'Last-Event-ID': sequence, ...(scope ? { [SCOPE_HEADER]: scope } : {}) },
        signal,
      })
      if (!response.ok || !response.body) throw new Error('SSE disconnected')
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
      let buffer = ''
      while (!signal.aborted) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += value
        let end: number
        while ((end = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, end)
          buffer = buffer.slice(end + 2)
          const fields = Object.fromEntries(
            block
              .split('\n')
              .filter((line) => !line.startsWith(':'))
              .map((line) => {
                const split = line.indexOf(':')
                return [line.slice(0, split), line.slice(split + 1).trim()]
              }),
          )
          if (fields.data) {
            sequence = fields.id || sequence
            const data = JSON.parse(fields.data)
            if (fields.event === 'workspace.changed' && data.resnapshot) sequence = '0'
            onEvent({ id: sequence, event: fields.event, data })
          }
        }
      }
    } catch {
      if (signal.aborted) break
    }
    await new Promise((resolve) => setTimeout(resolve, 1000))
  }
}
