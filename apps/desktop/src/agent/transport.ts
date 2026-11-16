import { DefaultChatTransport } from 'ai'
import { authorizedFetch } from '../api/client'

/** Subscriptions only: business submission and cancellation use typed REST calls. */
export function runTransport(runId: () => string) {
  const streamPath = () => `/api/v1/agent/runs/${encodeURIComponent(runId())}/stream`
  return new DefaultChatTransport({
    api: '/api/v1/agent/stream',
    fetch: (_url, init) => authorizedFetch(streamPath(), { method: 'GET', signal: init?.signal }),
    prepareReconnectToStreamRequest: () => ({ api: streamPath() }),
    resumeStreamIsReplay: true,
  })
}
