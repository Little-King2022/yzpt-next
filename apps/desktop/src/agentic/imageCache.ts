import { authorizedFetch } from '../api/client'

interface ImageEntry {
  objectUrl: string
  refs: number
  lastUsed: number
}

const MAX_CACHED_IMAGES = 96
const entries = new Map<string, ImageEntry>()
const inflight = new Map<string, Promise<string>>()
let clockCounter = 0

function cacheKey(src: string, scope?: string): string {
  return `${scope || ''}|${src}`
}

function evictIfNeeded() {
  if (entries.size <= MAX_CACHED_IMAGES) return
  const removable = [...entries.entries()]
    .filter(([, entry]) => entry.refs <= 0)
    .sort((a, b) => a[1].lastUsed - b[1].lastUsed)
  for (const [key, entry] of removable) {
    if (entries.size <= MAX_CACHED_IMAGES) break
    entries.delete(key)
    URL.revokeObjectURL(entry.objectUrl)
  }
}

/** Synchronous lookup that pins (`refs++`) an already-cached object URL if available. */
export function peekAuthorizedImage(src: string, scope?: string): string | null {
  if (!src) return null
  if (src.startsWith('data:')) return src
  const existing = entries.get(cacheKey(src, scope))
  if (!existing) return null
  existing.refs++
  existing.lastUsed = ++clockCounter
  return existing.objectUrl
}

/** Fetches (with in-flight deduplication) and pins (`refs++`) an authorized backend image URL. */
export async function acquireAuthorizedImage(
  src: string,
  scope?: string,
  signal?: AbortSignal,
): Promise<string> {
  if (!src) throw new Error('empty image src')
  if (src.startsWith('data:')) return src
  const hit = peekAuthorizedImage(src, scope)
  if (hit) return hit

  const key = cacheKey(src, scope)
  let pending = inflight.get(key)
  if (!pending) {
    pending = (async () => {
      const response = await authorizedFetch(src, {
        headers: scope === 'home' || scope === 'modelops' ? { 'X-Agent-Scope': scope } : {},
      })
      if (!response.ok) throw new Error(String(response.status))
      const blob = await response.blob()
      const objectUrl = URL.createObjectURL(blob)
      entries.set(key, { objectUrl, refs: 0, lastUsed: ++clockCounter })
      evictIfNeeded()
      return objectUrl
    })().finally(() => {
      inflight.delete(key)
    })
    inflight.set(key, pending)
  }

  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
  const objectUrl = await new Promise<string>((resolve, reject) => {
    const onAbort = () => reject(new DOMException('Aborted', 'AbortError'))
    signal?.addEventListener('abort', onAbort, { once: true })
    pending.then(
      (value) => {
        signal?.removeEventListener('abort', onAbort)
        resolve(value)
      },
      (error) => {
        signal?.removeEventListener('abort', onAbort)
        reject(error)
      },
    )
  })

  const stored = entries.get(key)
  if (stored) {
    stored.refs++
    stored.lastUsed = ++clockCounter
    return stored.objectUrl
  }
  entries.set(key, { objectUrl, refs: 1, lastUsed: ++clockCounter })
  return objectUrl
}

/** Releases one consumer reference; zero-ref entries remain warm until LRU eviction. */
export function releaseAuthorizedImage(src: string, scope?: string): void {
  if (!src || src.startsWith('data:')) return
  const existing = entries.get(cacheKey(src, scope))
  if (!existing) return
  existing.refs = Math.max(0, existing.refs - 1)
  existing.lastUsed = ++clockCounter
  evictIfNeeded()
}

/** Warms an image into the shared LRU cache in the background without throwing on failure. */
export function preloadAuthorizedImage(src: string, scope?: string): void {
  if (!src || src.startsWith('data:')) return
  const key = cacheKey(src, scope)
  if (entries.has(key) || inflight.has(key)) return
  void acquireAuthorizedImage(src, scope)
    .then(() => releaseAuthorizedImage(src, scope))
    .catch(() => undefined)
}

/** Test-only helper to reset cached object URLs between unit tests. */
export function clearAuthorizedImageCache(): void {
  for (const entry of entries.values()) URL.revokeObjectURL(entry.objectUrl)
  entries.clear()
  inflight.clear()
}
