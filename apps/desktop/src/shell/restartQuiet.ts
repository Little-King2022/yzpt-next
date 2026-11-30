import { t } from '../app/i18n'

/**
 * Failures that are expected while the backend restarts for a repair. Kept free of stores so the
 * error toast and the API layer can consult it without import cycles.
 */
const quiet = { offlineUntil: 0, draining: false }

/** `offlineUntil` is an epoch time (Infinity while the backend is down). */
export function setRestartQuiet(next: Partial<typeof quiet>) {
  Object.assign(quiet, next)
}

export function restartQuiet() {
  return Date.now() < quiet.offlineUntil
}

/** True for an offline or repair-fence failure inside the planned restart window. */
export function isRestartNoise(error: unknown): boolean {
  const code = (error as { code?: unknown } | null)?.code
  const message = typeof error === 'string' ? error : error instanceof Error ? error.message : ''
  const offline = restartQuiet()
  if (code === 'repair_draining') return offline || quiet.draining
  return offline && message === t('offline')
}
