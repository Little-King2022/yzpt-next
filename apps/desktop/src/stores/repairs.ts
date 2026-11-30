import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api, unwrap } from '../api/client'

export type RepairPhase =
  | 'waiting' | 'applying' | 'verifying' | 'restarting'
  | 'applied' | 'rolled_back' | 'rejected' | 'rollback_failed'
export type RepairStep = 'waiting' | 'applying' | 'verifying' | 'restarting'

/** Live progress pushed by the Electron repair supervisor (main process). */
export interface RepairProgress {
  id: string
  phase: RepairPhase
  waitingFor?: string
  checks?: string[]
  message?: string
  startedAt: number
  updatedAt: number
}

/** Durable journal state read from the backend once it is reachable. */
export interface RepairRecord {
  state: 'queued' | 'applying' | 'applied' | 'rolled_back' | 'rejected' | 'rollback_failed'
  message: string
  restartScope: 'backend' | 'application'
}

export const REPAIR_STEPS: RepairStep[] = ['waiting', 'applying', 'verifying', 'restarting']
const ACTIVE = new Set<RepairPhase>(REPAIR_STEPS)
const FAILED = new Set<RepairPhase>(['rolled_back', 'rejected', 'rollback_failed'])
export const repairActive = (phase: RepairPhase | undefined) => !!phase && ACTIVE.has(phase)
export const repairFailed = (phase: RepairPhase | undefined) => !!phase && FAILED.has(phase)

function recordPhase(state: RepairRecord['state']): RepairPhase {
  if (state === 'queued') return 'waiting'
  return state
}

/**
 * Application repairs staged by an Agent are applied by the Electron supervisor while the backend
 * is offline, so progress arrives over IPC; the journal record fills in after reloads and restarts.
 */
export const useRepairs = defineStore('repairs', () => {
  const live = ref<Record<string, RepairProgress>>({}),
    records = ref<Record<string, RepairRecord>>({}),
    /** The last active step of a repair that then failed, observed live in this window. */
    failedAt = ref<Record<string, RepairStep>>({})
  let unsubscribe: (() => void) | undefined
  const loading = new Map<string, Promise<void>>()

  function receive(progress: RepairProgress) {
    const previous = live.value[progress.id]
    if (repairFailed(progress.phase) && previous && repairActive(previous.phase))
      failedAt.value = { ...failedAt.value, [progress.id]: previous.phase as RepairStep }
    live.value = { ...live.value, [progress.id]: progress }
  }

  async function initialize() {
    if (unsubscribe || !window.yzpt?.app.onRepair) return
    unsubscribe = window.yzpt.app.onRepair((progress) => {
      receive(progress)
      if (!repairActive(progress.phase)) void refresh(progress.id).catch(() => undefined)
    })
    for (const progress of (await window.yzpt.app.repairs?.()) ?? []) receive(progress)
  }

  function dispose() {
    unsubscribe?.()
    unsubscribe = undefined
  }

  function refresh(id: string): Promise<void> {
    const pending = loading.get(id)
    if (pending) return pending
    const request = (async () => {
      const result = unwrap(await api().GET('/api/v1/agent/backend-repairs/{repair_id}', {
        params: { path: { repair_id: id } },
      }))
      records.value = {
        ...records.value,
        [id]: { state: result.state, message: result.message ?? '', restartScope: result.restart_scope ?? 'backend' },
      }
    })().finally(() => loading.delete(id))
    loading.set(id, request)
    return request
  }

  /** Live progress is newer than the journal until the repair finishes; then both agree. */
  function phase(id: string): RepairPhase | undefined {
    const progress = live.value[id]
    if (progress && (repairActive(progress.phase) || !records.value[id])) return progress.phase
    const record = records.value[id]
    return record ? recordPhase(record.state) : progress?.phase
  }

  function failedStep(id: string): RepairStep | undefined {
    const current = phase(id)
    if (!repairFailed(current)) return undefined
    return failedAt.value[id] ?? (current === 'rejected' ? 'waiting' : 'verifying')
  }

  const active = computed(() =>
    Object.values(live.value)
      .filter((progress) => repairActive(progress.phase))
      .sort((a, b) => a.updatedAt - b.updatedAt)
      .at(-1),
  )

  async function cancel(id: string) {
    return (await window.yzpt?.app.cancelRepair?.(id)) ?? false
  }

  return { live, records, active, initialize, dispose, refresh, phase, failedStep, cancel }
})
