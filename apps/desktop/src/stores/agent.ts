import { defineStore, storeToRefs } from 'pinia'
import { computed, reactive, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useWorkbench } from './workbench'
import { useRuns } from './runs'
import { useWorkbenchMode } from './mode'
import { emptyTranscript, followRun, type Block, type Transcript } from '../agentic/agui'

export type AgentRun = components['schemas']['AgentRunView']
export type AgentConfig = components['schemas']['AgentConfigView']
type ProfilesView = components['schemas']['AgentProfilesView']
type ModelSelection = components['schemas']['AgentModelSelection']
export type AgentSession = components['schemas']['AgentSessionView']
export type Folder = components['schemas']['FolderView']
export type Reference = components['schemas']['ReferenceView']
export type Attachment = components['schemas']['AttachmentView']
export type ReasoningEffort = 'default' | 'off' | 'low' | 'medium' | 'high'
export type SortMode = 'updated' | 'created' | 'title'

const ACTIVE = ['queued', 'running', 'waiting_job']
const SORT_KEY = 'yzpt.agentic.sort'
const MODEL_KEY = 'yzpt.agentic.model'
export const modelKey = (model?: ModelSelection | null) =>
  model ? JSON.stringify([model.profile_id, model.model_id]) : ''
function savedModel(): string {
  try {
    return globalThis.localStorage?.getItem(MODEL_KEY) || ''
  } catch {
    return ''
  }
}
function savedSort(): SortMode {
  try {
    const value = globalThis.localStorage?.getItem(SORT_KEY)
    return value === 'created' || value === 'title' ? value : 'updated'
  } catch {
    return 'updated'
  }
}
const RESUMABLE = ['paused', 'waiting_input', 'budget_exhausted', 'interrupted', 'failed']

/** Agentic workspace state. Runs, controls and sessions come from the shared run snapshot. */
export const useAgent = defineStore('agent', () => {
  const workbench = useWorkbench()
  const runState = useRuns()
  const { runs } = storeToRefs(runState)
  const selectedId = ref(''),
    conversationId = ref(''),
    config = ref<AgentConfig | null>(null)
  const submitting = ref(false),
    sendingControl = ref<'cancel' | 'pause' | null>(null)
  const transcripts = reactive(new Map<string, Transcript>())
  const following = new Map<string, AbortController>()
  const streamError = ref<Error | null>(null)
  const references = ref<Reference[]>([]),
    attachments = ref<Attachment[]>([]),
    reasoningEffort = ref<ReasoningEffort>('default'),
    useSelection = ref(true),
    sort = ref<SortMode>(savedSort())
  const modelChoices = ref<ProfilesView['available_models']>([])
  const preferredModel = ref(savedModel())
  const composerModel = computed(
    () =>
      modelChoices.value.find((item) => modelKey(item) === preferredModel.value) ??
      modelChoices.value.find(
        (item) =>
          item.profile_id === config.value?.config.profile_id &&
          item.model_id === config.value?.config.model_id,
      ) ??
      modelChoices.value[0],
  )
  /** Bumped whenever a conversation is opened or a new one started; the composer takes focus. */
  const composerFocus = ref(0)
  let pendingSubmission: components['schemas']['AgentRunCreate'] | undefined
  let pendingInputTarget: string | undefined
  let freshContext = false
  const pendingCancels = new Map<string, string>()
  const pendingPauses = new Map<string, string>(),
    pendingContinues = new Map<string, string>()
  let generation = 0
  let configurationRevision = 0

  function applyProfiles(profiles: ProfilesView) {
    config.value = profiles.active
    modelChoices.value = profiles.available_models
    if (
      !submitting.value &&
      pendingSubmission?.model_selection &&
      !modelChoices.value.some(
        (item) => modelKey(item) === modelKey(pendingSubmission?.model_selection),
      )
    ) {
      pendingSubmission = undefined
      pendingInputTarget = undefined
    }
  }

  function chooseModel(key: string) {
    if (!modelChoices.value.some((item) => modelKey(item) === key)) return
    preferredModel.value = key
    reasoningEffort.value = 'default'
    pendingSubmission = undefined
    pendingInputTarget = undefined
    try {
      globalThis.localStorage?.setItem(MODEL_KEY, key)
    } catch {
      return
    }
  }

  const sessions = computed(() => {
    const latest = new Map<string, AgentRun>()
    for (const run of runs.value) {
      if (run.parent_run_id) continue
      const prior = latest.get(run.conversation_id)
      if (!prior || prior.created_at < run.created_at) latest.set(run.conversation_id, run)
    }
    return [...latest.values()].sort((a, b) => b.created_at.localeCompare(a.created_at))
  })
  /** Conversation records with their newest root run, sorted by the chosen criterion. */
  const conversations = computed(() => {
    const newest = new Map(sessions.value.map((run) => [run.conversation_id, run]))
    const list = runState.sessionRecords
      .filter((session) => newest.has(session.id))
      .map((session) => ({ session, run: newest.get(session.id)! }))
    const key = sort.value
    return list.sort(
      (a, b) =>
        Number(!!b.session.pinned) - Number(!!a.session.pinned) ||
        (key === 'title'
          ? a.session.title.localeCompare(b.session.title, 'zh-CN')
          : key === 'created'
            ? b.session.created_at.localeCompare(a.session.created_at)
            : b.run.created_at.localeCompare(a.run.created_at)),
    )
  })
  /** The open conversation belongs to the home workspace, not to the open project. */
  const globalConversation = computed(() => runState.homeSessionIds.includes(conversationId.value))
  const selected = computed(() => runs.value.find((run) => run.id === selectedId.value))
  const turns = computed(() =>
    runs.value
      .filter((run) => !run.parent_run_id && run.conversation_id === conversationId.value)
      .sort((a, b) => a.created_at.localeCompare(b.created_at)),
  )
  const active = computed(() => !!selected.value && ACTIVE.includes(selected.value.status))
  const canContinue = computed(() => !!selected.value && RESUMABLE.includes(selected.value.status))
  const cancelling = computed(
    () =>
      sendingControl.value === 'cancel' ||
      runState.controls.some(
        (c) => c.run_id === selectedId.value && c.action === 'cancel' && c.status === 'pending',
      ),
  )
  const pausing = computed(
    () =>
      sendingControl.value === 'pause' ||
      runState.controls.some(
        (c) => c.run_id === selectedId.value && c.action === 'pause' && c.status === 'pending',
      ),
  )
  const streaming = computed(() =>
    turns.value.some((run) => transcripts.get(run.id)?.status === 'running'),
  )

  function title(run: AgentRun) {
    return (
      runState.sessionRecords.find((session) => session.id === run.conversation_id)?.title ||
      run.prompt.slice(0, 32)
    )
  }
  function transcript(runId: string) {
    let value = transcripts.get(runId)
    if (!value) {
      transcripts.set(runId, emptyTranscript(runId))
      value = transcripts.get(runId)!
    }
    return value
  }
  const openedRequests = new Set<string>()
  /** A finished live run may ask the desktop to open a project (create_project / open_project). */
  function openRequestedProject(value: Transcript) {
    const request = value.blocks.find(
      (block): block is Extract<Block, { kind: 'activity' }> =>
        block.kind === 'activity' && block.activityType === 'project_open',
    )
    const path = typeof request?.content.path === 'string' ? request.content.path : ''
    if (!request || !path || openedRequests.has(request.id + path)) return
    openedRequests.add(request.id + path)
    void workbench.perform(() => workbench.openRecentWorkspace(path))
  }
  /** Follows a run's AG-UI stream; idempotent and resumable from the durable cursor. */
  function follow(runId: string) {
    if (following.has(runId)) return
    const live = ACTIVE.includes(runs.value.find((item) => item.id === runId)?.status ?? '')
    const controller = new AbortController()
    following.set(runId, controller)
    const epoch = generation
    const value = transcript(runId)
    void (async () => {
      try {
        await followRun(value, controller.signal)
        streamError.value = null
        if (live && value.status === 'finished' && !controller.signal.aborted)
          openRequestedProject(value)
      } catch (error) {
        if (!controller.signal.aborted && epoch === generation)
          streamError.value = error instanceof Error ? error : new Error(String(error))
      } finally {
        if (following.get(runId) === controller) following.delete(runId)
      }
    })()
  }
  function stopFollowing() {
    for (const controller of following.values()) controller.abort()
    following.clear()
  }
  // New runs in the open conversation (continuations, A2UI actions) start streaming on arrival.
  watch(
    () => turns.value.map((run) => run.id + run.status),
    () => {
      for (const run of turns.value) {
        const value = transcripts.get(run.id)
        if (!value || (ACTIVE.includes(run.status) && !following.has(run.id))) follow(run.id)
        else if (value.status === 'running' && !following.has(run.id)) follow(run.id)
      }
      const newest = turns.value.at(-1)
      if (newest && selectedId.value !== newest.id && conversationId.value) {
        if (!selected.value || selected.value.conversation_id === conversationId.value)
          selectedId.value = newest.id
      }
    },
  )

  async function refresh() {
    const epoch = generation
    const revision = configurationRevision
    const [configuration, history] = await Promise.all([
      api().GET('/api/v1/agent/profiles'),
      runState.start(),
    ])
    if (epoch !== generation) return
    if (revision === configurationRevision) applyProfiles(unwrap(configuration))
    void history
  }
  async function openConversation(id: string) {
    conversationId.value = id
    streamError.value = null
    const list = turns.value
    selectedId.value = list.at(-1)?.id || ''
    for (const run of list) follow(run.id)
    composerFocus.value++
  }
  async function select(run: AgentRun) {
    await openConversation(run.conversation_id)
    selectedId.value = run.id
  }
  function contextSelection() {
    if (!useSelection.value) return { observation_id: null, experiment_id: null }
    return {
      observation_id: workbench.observationId || null,
      experiment_id: workbench.experimentId || null,
    }
  }
  async function submit(prompt: string, replay?: AgentRun) {
    if (!prompt.trim() || submitting.value) return
    submitting.value = true
    try {
      await workbench.flushDraft()
      if (!pendingSubmission || pendingSubmission.prompt !== prompt.trim()) {
        const inConversation =
          !!selected.value &&
          (!conversationId.value || selected.value.conversation_id === conversationId.value)
        pendingSubmission = {
          request_id: crypto.randomUUID(),
          prompt: prompt.trim(),
          ...(globalConversation.value
            ? { observation_id: null, experiment_id: null }
            : replay
              ? {
                  observation_id: replay.observation_id ?? null,
                  experiment_id: replay.experiment_id ?? null,
                }
              : contextSelection()),
          conversation_id: conversationId.value || selected.value?.conversation_id || null,
          references: globalConversation.value
            ? []
            : replay
              ? (replay.references ?? []).map((item) => ({
                  type: item.type as Reference['type'],
                  id: String(item.id),
                }))
              : references.value.map((item) => ({
                  type: item.type,
                  id: item.id,
                  experiment_id: item.type === 'material' ? item.parent_id : undefined,
                })),
          attachment_ids: globalConversation.value
            ? []
            : replay
              ? (replay.attachments ?? []).map((item) => String(item.id))
              : attachments.value.map((item) => item.id),
          reasoning_effort:
            !composerModel.value?.model.reasoning_effort_supported ||
            reasoningEffort.value === 'default'
              ? null
              : reasoningEffort.value,
          model_selection: composerModel.value
            ? { profile_id: composerModel.value.profile_id, model_id: composerModel.value.model_id }
            : null,
        }
        // Local status can lag the event stream (e.g. right after a cancel); confirm before routing.
        if (inConversation && (active.value || canContinue.value) && selected.value)
          runState.upsert(
            unwrap(
              await api().GET('/api/v1/agent/runs/{run_id}', {
                params: { path: { run_id: selected.value.id } },
              }),
            ),
          )
        pendingInputTarget =
          !freshContext &&
          !replay &&
          inConversation &&
          !references.value.length &&
          !attachments.value.length &&
          (active.value ||
            (canContinue.value &&
              ((!selected.value?.model_selection && !preferredModel.value) ||
                modelKey(selected.value.model_selection) ===
                  modelKey(pendingSubmission.model_selection))))
            ? selectedId.value
            : undefined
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
      if (!replay) {
        references.value = []
        attachments.value = []
      }
      runState.upsert(run)
      if (inputTarget && run.id === inputTarget) {
        await refresh()
        return true
      }
      conversationId.value = run.conversation_id
      selectedId.value = run.id
      if (!runState.sessionRecords.some((item) => item.id === run.conversation_id))
        void runState.reloadSessions()
      follow(run.id)
      return true
    } finally {
      submitting.value = false
    }
  }
  async function control(action: 'cancel' | 'pause') {
    const target = selectedId.value
    const pending = action === 'cancel' ? pendingCancels : pendingPauses
    sendingControl.value = action
    try {
      const requestId = pending.get(target) || crypto.randomUUID()
      pending.set(target, requestId)
      unwrap(
        await api().POST(
          action === 'cancel'
            ? '/api/v1/agent/runs/{run_id}:cancel'
            : '/api/v1/agent/runs/{run_id}:pause',
          { params: { path: { run_id: target } }, body: { request_id: requestId } },
        ),
      )
      pending.delete(target)
      await refresh()
    } finally {
      sendingControl.value = null
    }
  }
  async function cancel() {
    if (selected.value && !cancelling.value) await control('cancel')
  }
  async function pause() {
    if (selected.value && !pausing.value && !cancelling.value) await control('pause')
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
      selectedId.value = run.id
      follow(run.id)
    } finally {
      submitting.value = false
    }
  }
  async function reconnect() {
    for (const run of turns.value) {
      following.get(run.id)?.abort()
      following.delete(run.id)
      follow(run.id)
    }
  }
  async function newTask() {
    selectedId.value = ''
    conversationId.value = ''
    pendingSubmission = undefined
    pendingInputTarget = undefined
    freshContext = false
    streamError.value = null
    references.value = []
    attachments.value = []
    composerFocus.value++
  }
  async function reset() {
    generation++
    stopFollowing()
    transcripts.clear()
    await newTask()
    runs.value = []
    runState.reset()
    config.value = null
    modelChoices.value = []
  }
  async function saveProfiles(value: components['schemas']['AgentProfilesWrite']) {
    const profiles = unwrap(await api().PUT('/api/v1/agent/profiles', { body: value }))
    configurationRevision++
    applyProfiles(profiles)
    return profiles
  }
  function upsertSession(session: AgentSession) {
    const index = runState.sessionRecords.findIndex((item) => item.id === session.id)
    if (index < 0) runState.sessionRecords.push(session)
    else runState.sessionRecords[index] = session
  }
  async function patchSession(id: string, body: components['schemas']['SessionPatch']) {
    upsertSession(
      unwrap(
        await api().PATCH('/api/v1/agent/sessions/{session_id}', {
          params: { path: { session_id: id } },
          body,
        }),
      ),
    )
  }
  async function rename(name: string, id = conversationId.value) {
    if (id && name.trim()) await patchSession(id, { title: name.trim().slice(0, 120), move: false })
  }
  async function deleteConversation(id: string) {
    unwrap(
      await api().DELETE('/api/v1/agent/sessions/{session_id}', {
        params: { path: { session_id: id } },
      }),
    )
    runState.sessionRecords = runState.sessionRecords.filter((item) => item.id !== id)
    if (conversationId.value === id) await newTask()
  }
  async function regenerateTitle(id: string) {
    unwrap(
      await api().POST('/api/v1/agent/sessions/{session_id}/title:generate', {
        params: { path: { session_id: id } },
      }),
    )
  }
  async function createFolder(name: string) {
    const folder = unwrap(await api().POST('/api/v1/agent/folders', { body: { name } }))
    runState.folders.push(folder)
    return folder
  }
  async function renameFolder(id: string, name: string) {
    const folder = unwrap(
      await api().PUT('/api/v1/agent/folders/{folder_id}', {
        params: { path: { folder_id: id } },
        body: { name },
      }),
    )
    runState.folders = runState.folders.map((item) => (item.id === id ? folder : item))
  }
  async function deleteFolder(id: string) {
    unwrap(
      await api().DELETE('/api/v1/agent/folders/{folder_id}', {
        params: { path: { folder_id: id } },
      }),
    )
    runState.folders = runState.folders.filter((item) => item.id !== id)
    for (const session of runState.sessionRecords)
      if (session.folder_id === id) session.folder_id = null
  }
  async function moveConversation(id: string, folderId: string | null) {
    await patchSession(id, { folder_id: folderId, move: true })
  }
  function setSort(value: SortMode) {
    sort.value = value
    try {
      localStorage.setItem(SORT_KEY, value)
    } catch {
      // Preference only; the in-memory choice still applies.
    }
  }
  async function attachPaths(paths: string[]) {
    if (!paths.length) return
    const added = unwrap(
      await api().POST('/api/v1/agent/attachments', {
        body: { paths, conversation_id: conversationId.value || null },
      }),
    )
    attachments.value = [...attachments.value, ...added]
  }
  async function attachBlob(name: string, blob: Blob) {
    const buffer = new Uint8Array(await blob.arrayBuffer())
    let binary = ''
    for (let i = 0; i < buffer.length; i += 0x8000)
      binary += String.fromCharCode(...buffer.subarray(i, i + 0x8000))
    const added = unwrap(
      await api().POST('/api/v1/agent/attachments:upload', {
        body: {
          name,
          media_type: blob.type || 'application/octet-stream',
          data_base64: btoa(binary),
          conversation_id: conversationId.value || null,
        },
      }),
    )
    attachments.value = [...attachments.value, added]
  }
  async function searchReferences(q: string) {
    return unwrap(
      await api().GET('/api/v1/agent/references', { params: { query: { q, limit: 30 } } }),
    )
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
      if (conversationId.value !== run.conversation_id) await select(run)
    }
    useWorkbenchMode().change(action === 'takeover' ? 'classic' : 'agentic')
    if (action === 'takeover') workbench.openDocument('map')
  }
  return {
    runs,
    sessions,
    conversations,
    turns,
    transcripts,
    transcript,
    title,
    rename,
    selectedId,
    conversationId,
    selected,
    config,
    composerModel,
    modelChoices,
    chooseModel,
    submitting,
    cancelling,
    pausing,
    canContinue,
    active,
    globalConversation,
    streaming,
    streamError,
    references,
    attachments,
    reasoningEffort,
    useSelection,
    sort,
    composerFocus,
    refresh,
    select,
    openConversation,
    submit,
    cancel,
    pause,
    continueRun,
    handoff,
    reconnect,
    newTask,
    reset,
    saveProfiles,
    patchSession,
    deleteConversation,
    regenerateTitle,
    createFolder,
    renameFolder,
    deleteFolder,
    moveConversation,
    setSort,
    attachPaths,
    attachBlob,
    searchReferences,
  }
})
