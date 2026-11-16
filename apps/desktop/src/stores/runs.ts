import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { components } from '../api/schema'
import { api, eventStream, unwrap } from '../api/client'
import { useWorkbench } from './workbench'

export const useRuns = defineStore('agent-runs', () => {
  const runs = ref<components['schemas']['AgentRunView'][]>([])
  const controls = ref<components['schemas']['AgentControlView'][]>([])
  const artifacts = ref<Record<string, unknown>[]>([])
  const sessionRecords = ref<components['schemas']['AgentSessionView'][]>([])
  const events = ref<{ id: number; type: string; run_id: string; data: Record<string, unknown> }[]>(
    [],
  )
  const cursor = ref(0),
    workspaceId = ref(''),
    workspaceEpoch = ref('')
  let controller: AbortController | undefined
  let lifecycle = 0
  const versions = new Map<string, number>()
  function upsert(run: components['schemas']['AgentRunView']) {
    const index = runs.value.findIndex((item) => item.id === run.id)
    if (index < 0) runs.value.push(run)
    else runs.value[index] = run
  }
  function stop() {
    lifecycle++
    controller?.abort()
    controller = undefined
  }
  async function start() {
    stop()
    const generation = lifecycle
    const snapshot = unwrap(await api().GET('/api/v1/agent/snapshot'))
    if (generation !== lifecycle) return
    runs.value = snapshot.runs
    controls.value = snapshot.controls || []
    artifacts.value = snapshot.artifacts || []
    sessionRecords.value = snapshot.sessions || []
    cursor.value = snapshot.cursor
    workspaceId.value = snapshot.workspace_id
    workspaceEpoch.value = snapshot.workspace_epoch
    events.value = []
    versions.clear()
    controller = new AbortController()
    void eventStream(
      (event) => {
        if (generation !== lifecycle) return
        if (event.event === 'workspace.changed') {
          void useWorkbench().perform(start)
          return
        }
        const id = Number(event.id)
        if (!Number.isSafeInteger(id) || id <= cursor.value) return
        cursor.value = id
        const payload = event.data as Record<string, unknown>
        if (payload.workspace_id && payload.workspace_id !== workspaceId.value) return
        const runId = typeof payload.run_id === 'string' ? payload.run_id : ''
        if (event.event === 'artifact.created' && typeof payload.id === 'string') {
          const index = artifacts.value.findIndex((item) => item.id === payload.id)
          if (index < 0) artifacts.value.push(payload)
          else artifacts.value[index] = payload
        }
        if (!runId) return
        if (!['text.delta', 'text.completed'].includes(event.event))
          events.value = [
            ...events.value.slice(-199),
            { id, type: event.event, run_id: runId, data: payload },
          ]
        if (event.event.startsWith('control.') && typeof payload.request_id === 'string') {
          const index = controls.value.findIndex((item) => item.request_id === payload.request_id)
          const control = payload as unknown as components['schemas']['AgentControlView']
          if (index >= 0) controls.value[index] = control
          else controls.value.push(control)
        }
        if (
          event.event.startsWith('agent.') ||
          event.event.startsWith('subrun.') ||
          event.event === 'plan.updated' ||
          event.event === 'control.acknowledged'
        ) {
          const targets = [
            runId,
            ...(typeof payload.child_run_id === 'string' ? [payload.child_run_id] : []),
          ]
          for (const target of targets) {
            versions.set(target, id)
            void useWorkbench().perform(async () => {
              const run = unwrap(
                await api().GET('/api/v1/agent/runs/{run_id}', {
                  params: { path: { run_id: target } },
                }),
              )
              if (generation === lifecycle && versions.get(target) === id) upsert(run)
            })
          }
        }
      },
      controller.signal,
      String(snapshot.cursor),
    )
  }
  function reset() {
    stop()
    runs.value = []
    controls.value = []
    events.value = []
    artifacts.value = []
    sessionRecords.value = []
    cursor.value = 0
  }
  return {
    runs,
    controls,
    artifacts,
    sessionRecords,
    events,
    cursor,
    workspaceId,
    workspaceEpoch,
    upsert,
    start,
    stop,
    reset,
  }
})
