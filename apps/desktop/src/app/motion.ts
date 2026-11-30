export type MotionPreference = 'full' | 'system' | 'reduced'
export const defaultMotionPreference: MotionPreference = 'full'
export const appearanceCacheKey = 'yzpt.appearance'

export function normalizeMotion(value: unknown): MotionPreference {
  return value === 'system' || value === 'reduced' ? value : defaultMotionPreference
}

const systemMotion = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)')
const listeners = new Set<(reduced: boolean) => void>()
let preference: MotionPreference = defaultMotionPreference
let reduced = false

function syncMotion() {
  const next = preference === 'reduced' || (preference === 'system' && !!systemMotion?.matches)
  if (typeof document !== 'undefined')
    document.documentElement.dataset.motion = next ? 'reduced' : 'full'
  if (next !== reduced) {
    reduced = next
    for (const listener of listeners) listener(reduced)
  }
}

export function setMotionPreference(value: MotionPreference) {
  preference = value
  syncMotion()
}

export function motionIsReduced() {
  return reduced
}

export function onMotionChange(listener: (reduced: boolean) => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

// Apply the cached preference before backend settings arrive.
try {
  const cached = JSON.parse(globalThis.window?.localStorage.getItem(appearanceCacheKey) ?? 'null')
  preference = normalizeMotion(cached?.motion)
} catch {
  // The cache can be unavailable in a renderer with storage disabled.
}
syncMotion()
systemMotion?.addEventListener('change', syncMotion)
globalThis.window?.addEventListener('storage', (event) => {
  if (event.key !== appearanceCacheKey) return
  try {
    setMotionPreference(normalizeMotion(JSON.parse(event.newValue ?? 'null')?.motion))
  } catch {
    setMotionPreference(defaultMotionPreference)
  }
})
