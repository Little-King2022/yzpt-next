import { t, type TextKey } from '../app/i18n'
import { nextTick } from 'vue'
import type { MotionPreference } from '../app/motion'
import type { WorkspaceLoadPhase } from '../stores/workbench'

export interface LaunchProgress {
  phase: WorkspaceLoadPhase
  name: string
  motion: MotionPreference
}

export type LaunchUpdate = LaunchProgress | 'ready' | 'retryable-error' | 'unavailable'

// Milestones reflect completed setup rather than elapsed time.
export const loadingStages: Record<WorkspaceLoadPhase, { label: TextKey; progress: number }> = {
  connect: { label: 'workspaceConnecting', progress: 12 },
  open: { label: 'workspaceOpening', progress: 0 },
  close: { label: 'workspaceClosing', progress: 0 },
  structure: { label: 'workspaceStructure', progress: 45 },
  observation: { label: 'workspaceObservation', progress: 75 },
  view: { label: 'workspaceView', progress: 92 },
}

export function estimateLaunchProgress(elapsedMs: number): number {
  // Approach 96% gradually so a slow launch still has time to advance.
  const ceiling = 96
  const halfTimeMs = 3_000
  return Math.floor(ceiling * (elapsedMs / (elapsedMs + halfTimeMs)))
}

export function afterPaint(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()))
  })
}

/** Hidden native startup windows can throttle rAF to 1 Hz despite backgroundThrottling=false.
 * Wait for Vue and layout, with normal two-frame scheduling when available. The fallback
 * confirms layout only; the main process still owns showing the window and its first paint.
 */
export async function afterStartupLayout(signal: AbortSignal): Promise<void> {
  await nextTick()
  if (signal.aborted) return
  await new Promise<void>(resolve => {
    let first = 0, second = 0
    const finish = () => {
      clearTimeout(timer)
      cancelAnimationFrame(first)
      cancelAnimationFrame(second)
      signal.removeEventListener('abort', finish)
      resolve()
    }
    const timer = setTimeout(() => {
      if (!signal.aborted) document.documentElement.getBoundingClientRect()
      finish()
    }, 100)
    signal.addEventListener('abort', finish, { once: true })
    first = requestAnimationFrame(() => {
      second = requestAnimationFrame(finish)
    })
  })
}

export function completeLoading(container: Element) {
  const meter = container.querySelector<HTMLElement>('.load-meter')
  if (!meter) return
  meter.style.setProperty('--load-progress', '100%')
  meter.setAttribute('aria-valuenow', '100')
  meter.setAttribute('aria-valuetext', `${t('ready')} · 100%`)
  meter.querySelector('.load-meter-value')!.textContent = '100%'
}
