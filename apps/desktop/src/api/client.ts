import createClient from 'openapi-fetch'
import type { paths, components } from './schema'
import { t } from '../app/i18n'

let credentials = { baseUrl: '', token: '' }
let client = createClient<paths>()
async function backendFetch(input: RequestInfo | URL, init?: RequestInit) {
  try {
    return await fetch(input, init)
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new Error(t('offline'))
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
  return backendFetch(backendUrl(path), {
    ...init,
    headers: { ...init.headers, Authorization: `Bearer ${credentials.token}` },
  })
}
export async function eventStream(
  onEvent: (event: { id: string; event: string; data: unknown }) => void,
  signal: AbortSignal,
  initialSequence = '0',
) {
  let sequence = initialSequence
  while (!signal.aborted) {
    try {
      const response = await authorizedFetch('/api/v1/events', {
        headers: { 'Last-Event-ID': sequence },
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
