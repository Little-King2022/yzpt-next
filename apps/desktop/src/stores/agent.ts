import { defineStore, storeToRefs } from 'pinia'
import { computed, ref } from 'vue'
import { useChat } from '@ai-sdk/vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useWorkbench } from './workbench'
import { runTransport } from '../agent/transport'
import { useRuns } from './runs'
import { useWorkbenchMode } from './mode'

export type AgentRun = components['schemas']['AgentRunView']
export type AgentConfig = components['schemas']['AgentConfigView']
export const useAgent = defineStore('agent', () => {
  const workbench = useWorkbench()
  const runState = useRuns()
  const { runs } = storeToRefs(runState)
  const selectedId = ref(''),
    config = ref<AgentConfig | null>(null)
  const submitting = ref(false),
    sendingControl = ref<'cancel' | 'pause' | null>(null)
  let pendingSubmission: components['schemas']['AgentRunCreate'] | undefined
  let pendingInputTarget: string | undefined
  let freshContext = false
  const pendingCancels = new Map<string, string>()
  const pendingPauses = new Map<string, string>(),
    pendingContinues = new Map<string, string>()
  const streamingRunId = ref('')
  const chat = useChat({ transport: runTransport(() => streamingRunId.value) })
  const sessions = computed(() => {
    const latest = new Map<string, AgentRun>()
    for (const run of runs.value) {
      if (run.parent_run_id) continue
      const prior = latest.get(run.conversation_id)
      if (!prior || prior.created_at < run.created_at) latest.set(run.conversation_id, run)
    }
    return [...latest.values()].sort((a, b) => b.created_at.localeCompare(a.created_at))
  })
  const selected = computed(() => runs.value.find((run) => run.id === selectedId.value))
  const active = computed(
    () => selected.value && ['queued', 'running', 'waiting_job'].includes(selected.value.status),
  )
  const canContinue = computed(
    () =>
      selected.value &&
      ['paused', 'waiting_input', 'budget_exhausted', 'interrupted', 'failed'].includes(
        selected.value.status,
      ),
  )
  const cancelling = computed(
    () =>
      sendingControl.value === 'cancel' ||
      runState.controls.some(
        (control) =>
          control.run_id === selectedId.value &&
          control.action === 'cancel' &&
          control.status === 'pending',
      ),
  )
  const pausing = computed(
    () =>
      sendingControl.value === 'pause' ||
      runState.controls.some(
        (control) =>
          control.run_id === selectedId.value &&
          control.action === 'pause' &&
          control.status === 'pending',
      ),
  )
  const streaming = computed(() => ['submitted', 'streaming'].includes(chat.status.value))
  let generation = 0
  let selectionGeneration = 0
  function title(run: AgentRun) {
    return (
      runState.sessionRecords.find((session) => session.id === run.conversation_id)?.title ||
      run.prompt.slice(0, 32)
    )
  }
  async function rename(name: string) {
    if (!selected.value || !name.trim()) return
    const session = unwrap(
      await api().PUT('/api/v1/agent/sessions/{session_id}', {
        params: { path: { session_id: selected.value.conversation_id } },
        body: { title: name.trim().slice(0, 120) },
      }),
    )
    const index = runState.sessionRecords.findIndex((item) => item.id === session.id)
    if (index < 0) runState.sessionRecords.push(session)
    else runState.sessionRecords[index] = session
  }

  async function refresh() {
    const epoch = generation
    const [configuration, history] = await Promise.all([
      api().GET('/api/v1/agent/config'),
      runState.start(),
    ])
    if (epoch !== generation) return
    config.value = unwrap(configuration)
    void history
  }
  async function select(run: AgentRun) {
    const selection = ++selectionGeneration
    await chat.stop()
    selectedId.value = run.id
    chat.messages.value = []
    chat.clearError()
    const history = runs.value
      .filter(
        (item) =>
          !item.parent_run_id &&
          item.conversation_id === run.conversation_id &&
          item.created_at <= run.created_at,
      )
      .sort((a, b) => a.created_at.localeCompare(b.created_at))
    for (const item of history) {
      if (selection !== selectionGeneration) return
      streamingRunId.value = item.id
      chat.messages.value = [
        ...chat.messages.value,
        { id: `${item.id}-user`, role: 'user', parts: [{ type: 'text', text: item.prompt }] },
      ]
      await chat.resumeStream()
    }
    await refresh()
  }
  async function submit(prompt: string) {
    if (!prompt.trim() || submitting.value || (streaming.value && !active.value)) return
    submitting.value = true
    try {
      await workbench.flushDraft()
      if (!pendingSubmission || pendingSubmission.prompt !== prompt.trim()) {
        pendingSubmission = {
          request_id: crypto.randomUUID(),
          prompt: prompt.trim(),
          observation_id: workbench.observationId || null,
          experiment_id: workbench.experimentId || null,
          conversation_id: selected.value?.conversation_id || null,
        }
        pendingInputTarget =
          !freshContext && (active.value || canContinue.value) ? selectedId.value : undefined
      }
      const inputTarget = pendingInputTarget
      const run = inputTarget
        ? unwrap(
            await api().POST('/api/v1/agent/runs/{run_id}/inputs', {
              params: { path: { run_id: inputTarget } },
              body: {
                request_id: pendingSubmission.request_id,
                prompt: pendingSubmission.prompt,
                new_intent: false,
              },
            }),
          )
        : unwrap(await api().POST('/api/v1/agent/runs', { body: pendingSubmission }))
      pendingSubmission = undefined
      pendingInputTarget = undefined
      freshContext = false
      runState.upsert(run)
      if (inputTarget && run.id === inputTarget) {
        await refresh()
        return true
      }
      selectedId.value = run.id
      streamingRunId.value = run.id
      runs.value = [run, ...runs.value.filter((item) => item.id !== run.id)]
      chat.clearError()
      // The POST is confirmed. Streaming no longer owns the composer or its submission lock.
      void workbench.perform(async () => {
        await chat.sendMessage({ text: prompt.trim() })
        await refresh()
      })
      return true
    } finally {
      submitting.value = false
    }
  }
  async function cancel() {
    if (!selected.value || cancelling.value) return
    sendingControl.value = 'cancel'
    try {
      const requestId = pendingCancels.get(selectedId.value) || crypto.randomUUID()
      pendingCancels.set(selectedId.value, requestId)
      unwrap(
        await api().POST('/api/v1/agent/runs/{run_id}:cancel', {
          params: { path: { run_id: selectedId.value } },
          body: { request_id: requestId },
        }),
      )
      pendingCancels.delete(selectedId.value)
      await refresh()
    } finally {
      sendingControl.value = null
    }
  }
  async function pause() {
    if (!selected.value || pausing.value || cancelling.value) return
    sendingControl.value = 'pause'
    try {
      const requestId = pendingPauses.get(selectedId.value) || crypto.randomUUID()
      pendingPauses.set(selectedId.value, requestId)
      unwrap(
        await api().POST('/api/v1/agent/runs/{run_id}:pause', {
          params: { path: { run_id: selectedId.value } },
          body: { request_id: requestId },
        }),
      )
      pendingPauses.delete(selectedId.value)
      await refresh()
    } finally {
      sendingControl.value = null
    }
  }
  async function continueRun(budget?: components['schemas']['AgentBudget']) {
    if (!selected.value || !canContinue.value || submitting.value) return
    submitting.value = true
    try {
      const predecessor = selectedId.value
      const requestId = pendingContinues.get(predecessor) || crypto.randomUUID()
      pendingContinues.set(predecessor, requestId)
      const run = unwrap(
        await api().POST('/api/v1/agent/runs/{run_id}:continue', {
          params: { path: { run_id: predecessor } },
          body: { request_id: requestId, budget },
        }),
      )
      pendingContinues.delete(predecessor)
      runState.upsert(run)
      await select(run)
    } finally {
      submitting.value = false
    }
  }
  async function reconnect() {
    if (!selectedId.value || streaming.value) return
    if (selected.value) await select(selected.value)
  }
  async function newTask() {
    selectionGeneration++
    await chat.stop()
    selectedId.value = ''
    streamingRunId.value = ''
    pendingSubmission = undefined
    pendingInputTarget = undefined
    freshContext = false
    chat.messages.value = []
    chat.clearError()
  }
  async function reset() {
    generation++
    await newTask()
    runs.value = []
    runState.reset()
    config.value = null
  }
  async function saveConfig(value: components['schemas']['AgentModelConfig']) {
    config.value = unwrap(await api().PUT('/api/v1/agent/config', { body: value }))
  }
  async function handoff(action: 'takeover' | 'release', runId = selectedId.value) {
    const run = runs.value.find((item) => item.id === runId)
    if (!run?.observation_id) return
    if (
      action === 'takeover' &&
      run.observation_id !== workbench.observationId &&
      !(await workbench.switchObservation(run.observation_id))
    )
      return
    await workbench.flushDraft()
    unwrap(
      await api().POST('/api/v1/agent/runs/{run_id}/handoff', {
        params: { path: { run_id: runId } },
        body: { request_id: crypto.randomUUID(), action },
      }),
    )
    await refresh()
    if (action === 'release') {
      freshContext = true
      if (selectedId.value !== runId) await select(run)
    }
    useWorkbenchMode().change(action === 'takeover' ? 'classic' : 'agent')
    if (action === 'takeover') workbench.openDocument('map')
  }
  return {
    runs,
    sessions,
    title,
    rename,
    selectedId,
    selected,
    config,
    submitting,
    cancelling,
    pausing,
    canContinue,
    active,
    streaming,
    messages: chat.messages,
    streamStatus: chat.status,
    streamError: chat.error,
    refresh,
    select,
    submit,
    cancel,
    pause,
    continueRun,
    handoff,
    reconnect,
    newTask,
    reset,
    saveConfig,
  }
})
