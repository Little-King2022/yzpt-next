import { defineStore, storeToRefs } from 'pinia'
import { computed, reactive, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, BOT_MAIN_SESSION_ID, homeScope, modelopsScope, scopeHeader, unwrap, type AgentScope } from '../api/client'
import { t } from '../app/i18n'
import { useWorkbench } from './workbench'
import { useRuns } from './runs'
import { useBot } from './bot'
import { useWorkbenchMode } from './mode'
import { emptyTranscript, followRun, restoreTranscript, type Block, type Transcript } from '../agentic/agui'
import { isRestartNoise } from '../shell/restartQuiet'
import { historyTurnText } from '../agentic/historyText'

export const BOT_CONVERSATION_ID = BOT_MAIN_SESSION_ID

export type AgentRun = components['schemas']['AgentRunView']
export type AgentConfig = components['schemas']['AgentConfigView']
type ProfilesView = components['schemas']['AgentProfilesView']
type ModelSelection = components['schemas']['AgentModelSelection']
type Submission = components['schemas']['AgentRunCreate']
export type AgentSession = components['schemas']['AgentSessionView']
export type Folder = components['schemas']['FolderView']
export type Reference = components['schemas']['ReferenceView']
export type Attachment = components['schemas']['AttachmentView']
export type ReasoningEffort = 'default' | 'off' | 'low' | 'medium' | 'high'
export type WebMode = NonNullable<AgentRun['web_mode']>
export type SortMode = 'updated' | 'created' | 'title'

const ACTIVE = ['queued', 'running', 'waiting_job']
const SORT_KEY = 'yzpt.agentic.sort'
const EFFORT_KEY = 'yzpt.agentic.reasoningEffort.'
export const modelKey = (model?: ModelSelection | null) =>
  model ? JSON.stringify([model.profile_id, model.model_id]) : ''
function savedSort(): SortMode {
  try {
    const value = globalThis.localStorage?.getItem(SORT_KEY)
    return value === 'created' || value === 'title' ? value : 'updated'
  } catch {
    return 'updated'
  }
}
function savedEffort(key: string): ReasoningEffort {
  try {
    const value = globalThis.localStorage?.getItem(EFFORT_KEY + key)
    if (value === 'off' || value === 'low' || value === 'medium' || value === 'high') return value
  } catch {
    // Storage may be unavailable in the current renderer.
  }
  return 'default'
}
const RESUMABLE = ['paused', 'waiting_input', 'budget_exhausted', 'interrupted', 'failed']

/** Agentic workspace state. Runs, controls and sessions come from the shared run snapshot. */
export const useAgent = defineStore('agent', () => {
  const workbench = useWorkbench()
  const runState = useRuns()
  const { runs } = storeToRefs(runState)
  const selectedId = ref(''),
    conversationId = ref(''),
    submittedRunId = ref(''),
    config = ref<AgentConfig | null>(null)
  const submitting = ref(false),
    sendingControl = ref<'cancel' | 'pause' | null>(null)
  const transcripts = reactive(new Map<string, Transcript>())
  const transcriptRevision = ref(0)
  const followingRevision = ref(0)
  const following = new Map<string, AbortController>()
  const historyRequests = new Set<AbortController>()
  const historyQueue = new Set<string>()
  const historySlots = new Set<AbortController>()
  const historyLoading = reactive(new Set<string>())
  const replayedHistory = reactive(new WeakSet<Transcript>())
  const requestedHistory = reactive(new Set<string>())
  const requestedInGeneration = new Set<string>()
  const historyFirstId = ref('')
  let followGeneration = 0
  let clipboardOperation = 0
  let historyTimer: ReturnType<typeof setTimeout> | undefined
  const streamError = ref<Error | null>(null)
  const references = ref<Reference[]>([]),
    attachments = ref<Attachment[]>([]),
    deepSearch = ref(false),
    webSearchEnabled = ref(true),
    deepseekTtsAvailable = ref(false),
    useSelection = ref(true),
    sort = ref<SortMode>(savedSort())
  const modelChoices = ref<ProfilesView['available_models']>([])
  const draftModel = ref('')
  const botDraftModel = ref('')
  const savingModels = reactive(new Set<string>())
  const savingModel = computed(() => savingModels.has(conversationId.value))
  // The Bot has a fixed ID before its first run creates a persisted session.
  const botWithoutSession = computed(() => conversationId.value === BOT_CONVERSATION_ID &&
    !runState.sessionRecords.some((item) => item.id === BOT_CONVERSATION_ID) &&
    !sessions.value.some((run) => run.conversation_id === BOT_CONVERSATION_ID))
  const preferredModel = computed(() => {
    const id = conversationId.value
    if (!id) return draftModel.value
    if (botWithoutSession.value) return botDraftModel.value
    const record = runState.sessionRecords.find((item) => item.id === id)
    const latestRun = sessions.value.find((run) => run.conversation_id === id)
    return modelKey(record?.model_selection ?? latestRun?.model_selection)
  })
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
  const effortChoices = reactive(new Map<string, ReasoningEffort>())
  const effortKey = computed(() => composerModel.value?.model.reasoning_effort_supported
    ? modelKey(composerModel.value) : '')
  const reasoningEffort = computed<ReasoningEffort>({
    get() {
      const key = effortKey.value
      return key ? effortChoices.get(key) ?? savedEffort(key) : 'default'
    },
    set(value) {
      const key = effortKey.value
      if (!key) return
      effortChoices.set(key, value)
      try {
        if (value === 'default') localStorage.removeItem(EFFORT_KEY + key)
        else localStorage.setItem(EFFORT_KEY + key, value)
      } catch {
        // Keep the choice for this application session.
      }
    },
  })
  /** Bumped whenever a conversation is opened or a new one started; the composer takes focus. */
  const composerFocus = ref(0)
  let pendingSubmission: components['schemas']['AgentRunCreate'] | undefined
  type SubmitIntent = 'message' | 'recommendation' | 'editedRecommendation'
  let pendingIntent: SubmitIntent = 'message'
  let pendingInputTarget: string | undefined
  let freshContext = false
  const pendingCancels = new Map<string, string>()
  const pendingPauses = new Map<string, string>(),
    pendingContinues = new Map<string, string>()
  let generation = 0
  let configurationRevision = 0

  function applyProfiles(profiles: ProfilesView) {
    config.value = profiles.active
    deepseekTtsAvailable.value = profiles.deepseek_tts_available ?? false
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

  async function chooseModel(key: string) {
    const model = modelChoices.value.find((item) => modelKey(item) === key)
    if (!model || active.value || submitting.value || savingModel.value) return
    const id = conversationId.value
    pendingSubmission = undefined
    pendingInputTarget = undefined
    if (botWithoutSession.value) {
      botDraftModel.value = key
      return
    }
    if (!id) {
      draftModel.value = key
      return
    }
    savingModels.add(id)
    try {
      await patchSession(id, {
        move: false,
        model_selection: { profile_id: model.profile_id, model_id: model.model_id },
      })
    } finally {
      savingModels.delete(id)
    }
  }

  const sessions = computed(() => {
    const latest = new Map<string, AgentRun>()
    for (const run of runs.value) {
      if (run.parent_run_id) continue
      const prior = latest.get(run.conversation_id)
      if (!prior || prior.created_at < run.created_at ||
        (prior.created_at === run.created_at && (prior.archive_index ?? 0) < (run.archive_index ?? 0))) latest.set(run.conversation_id, run)
    }
    return [...latest.values()].sort((a, b) => b.created_at.localeCompare(a.created_at))
  })
  /** Conversation records with their newest root run, sorted by the chosen criterion. */
  const conversations = computed(() => {
    const newest = new Map(sessions.value.map((run) => [run.conversation_id, run]))
    const list = runState.sessionRecords
      .filter((session) => newest.has(session.id) && !runState.modelopsSessionIds.includes(session.id))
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
  /** True when viewing the single persistent Personal Bot stream (`bot-main`). */
  const isBotConversation = computed(() => conversationId.value === BOT_CONVERSATION_ID)
  /** The open conversation belongs to the home/bot workspace, not to the open project. */
  const globalConversation = computed(
    () => isBotConversation.value || runState.homeSessionIds.includes(conversationId.value),
  )
  /** Model workshop: the task whose CV Agent conversation the dock shows, if the workshop is open. */
  const workshopTaskId = ref('')
  let mainConversationId = ''
  const workshopConversation = computed(() =>
    runState.modelopsSessionIds.includes(conversationId.value),
  )
  /** Backend runtime of the open (or about-to-start) conversation; null is the project/home default. */
  const conversationScope = computed<AgentScope | null>(() =>
    globalConversation.value
      ? 'home'
      : workshopConversation.value || (!conversationId.value && workshopTaskId.value)
        ? 'modelops'
        : null,
  )
  function binding(scope: AgentScope | null) {
    return scope === 'home' ? runState.homeBinding : scope === 'modelops' ? runState.modelopsBinding
      : { workspace_id: runState.workspaceId, workspace_epoch: runState.workspaceEpoch }
  }
  function scopeForRun(id: string): AgentScope | null {
    return homeScope.runs.has(id) ? 'home' : modelopsScope.runs.has(id) ? 'modelops' : null
  }
  const historyScopeKey = computed(() => JSON.stringify([
    conversationScope.value, binding(conversationScope.value), conversationId.value,
  ]))
  type TurnView = { open: Record<string, boolean>; details: Record<string, boolean>; editing: boolean; draft: string }
  type SurfaceView = { form: Record<string, unknown>; ui: Record<string, unknown>; submitted: boolean; busy: boolean }
  const turnViews = reactive(new Map<string, TurnView>())
  const surfaceViews = reactive(new Map<string, SurfaceView>())
  function viewKey(runId: string) { return JSON.stringify([scopeForRun(runId), binding(scopeForRun(runId)), runId]) }
  function turnView(runId: string): TurnView {
    const key = viewKey(runId)
    if (!turnViews.has(key)) turnViews.set(key, { open: {}, details: {}, editing: false, draft: '' })
    return turnViews.get(key)!
  }
  function surfaceView(runId: string, surfaceId: string, version: number): SurfaceView {
    const key = JSON.stringify([viewKey(runId), surfaceId, version])
    if (!surfaceViews.has(key)) surfaceViews.set(key, { form: {}, ui: {}, submitted: false, busy: false })
    return surfaceViews.get(key)!
  }
  const selected = computed(() => runs.value.find((run) => run.id === selectedId.value))
  function conversationTurns(id: string) {
    const branch: AgentRun[] = []
    const ordered = runs.value
      .filter((run) => !run.parent_run_id && run.conversation_id === id)
      .sort((a, b) => a.created_at.localeCompare(b.created_at) ||
        (a.archive_index ?? 0) - (b.archive_index ?? 0))
    for (const run of ordered) {
      const replaced = run.replaces_run_id && branch.findIndex((item) => item.id === run.replaces_run_id)
      if (typeof replaced === 'number' && replaced >= 0) branch.splice(replaced)
      branch.push(run)
    }
    return branch
  }
  const turns = computed(() => conversationTurns(conversationId.value))
  /** Metadata is cheap. Only explicitly requested rows are restored/subscribed. */
  const visibleTurns = computed(() => {
    const all = turns.value
    const first = all.findIndex(run => run.id === historyFirstId.value)
    return all.slice(first < 0 ? Math.max(0, all.length - 3) : first)
  })
  const hasOlderHistory = computed(() => turns.value.length > visibleTurns.value.length)
  function historyReady(id: string) {
    const value = transcripts.get(id)
    return !!value && (replayedHistory.has(value) || ACTIVE.includes(runs.value.find(run => run.id === id)?.status ?? ''))
  }
  function requestHistory(ids: string[]) {
    const branch = new Set(turns.value.map(run => run.id))
    for (const id of [...ids].reverse()) {
      if (!branch.has(id)) continue
      requestedHistory.add(id)
      if (!requestedInGeneration.has(id)) follow(id)
    }
  }
  function loadOlderHistory() {
    const first = turns.value.length - visibleTurns.value.length
    if (first <= 0) return
    const head = visibleTurns.value[0]?.id
    if (head && (historyQueue.has(head) || historyLoading.has(head))) return
    const page = turns.value.slice(Math.max(0, first - 6), first)
    historyFirstId.value = page[0].id
    requestHistory(page.map(run => run.id))
  }
  function revealHistory(runId: string) {
    const index = turns.value.findIndex(run => run.id === runId)
    if (index < 0) return false
    const page = turns.value.slice(Math.max(0, index - 1), index + 2)
    const start = turns.value.length - visibleTurns.value.length
    if (index < start) historyFirstId.value = page[0].id
    requestHistory(page.map(run => run.id))
    return true
  }
  async function display(runId: string, signal: AbortSignal) {
    const scope = scopeForRun(runId)
    const expected = { ...binding(scope) }
    const snapshot = unwrap(await api().GET('/api/v1/agent/runs/{run_id}/display', {
      params: { path: { run_id: runId } }, headers: scopeHeader(scope), signal,
    }))
    const current = binding(scope)
    if (snapshot.version !== 1 || snapshot.run_id !== runId ||
      (expected.workspace_id && snapshot.workspace_id !== expected.workspace_id) ||
      (expected.workspace_epoch && snapshot.workspace_epoch !== expected.workspace_epoch) ||
      expected.workspace_id !== current.workspace_id || expected.workspace_epoch !== current.workspace_epoch)
      throw new DOMException('History binding changed', 'AbortError')
    return restoreTranscript(runId, snapshot.cursor, snapshot.events)
  }
  async function searchHistory(query: string, offset: number, signal: AbortSignal) {
    const key = historyScopeKey.value
    const expected = { ...binding(conversationScope.value) }
    const result = unwrap(await api().GET('/api/v1/agent/sessions/{session_id}/search', {
      params: { path: { session_id: conversationId.value }, query: { q: query, offset, limit: 30 } },
      headers: scopeHeader(conversationScope.value), signal,
    }))
    if (key !== historyScopeKey.value || signal.aborted ||
      (expected.workspace_id && result.workspace_id !== expected.workspace_id) ||
      (expected.workspace_epoch && result.workspace_epoch !== expected.workspace_epoch)) return null
    return result
  }
  /** Explicit copy can read any old run without mounting it or loading intervening history. */
  async function answerText(runId: string) {
    const key = historyScopeKey.value
    const controller = new AbortController()
    historyRequests.add(controller)
    try {
      const live = ACTIVE.includes(runs.value.find(run => run.id === runId)?.status ?? '')
      const value = live && transcripts.has(runId) ? transcripts.get(runId)! : await display(runId, controller.signal)
      if (controller.signal.aborted || key !== historyScopeKey.value) return null
      return value.blocks.filter((block): block is Extract<Block, { kind: 'text' }> => block.kind === 'text')
        .map(block => block.text).join('\n\n')
    } catch (error) {
      if (controller.signal.aborted || key !== historyScopeKey.value) return null
      throw error
    } finally { historyRequests.delete(controller) }
  }
  function cancelHistoryCopy() {
    clipboardOperation++
    for (const controller of historyRequests) controller.abort()
  }
  async function copyAnswer(runId: string) {
    cancelHistoryCopy()
    const operation = clipboardOperation
    const text = await answerText(runId)
    if (text !== null && operation === clipboardOperation) await navigator.clipboard.writeText(text)
  }
  async function copyConversation() {
    cancelHistoryCopy()
    const operation = clipboardOperation
    const key = historyScopeKey.value
    const epoch = followGeneration
    const list = [...turns.value]
    const controls = [...runState.controls]
    const text = Array<string>(list.length)
    let next = 0
    let cancelled = false
    await Promise.all(Array.from({ length: 2 }, async () => {
      while (next < list.length && !cancelled && operation === clipboardOperation && epoch === followGeneration && key === historyScopeKey.value) {
        const index = next++, run = list[index]
        const answer = await answerText(run.id)
        if (answer === null) { cancelled = true; return }
        text[index] = historyTurnText(run, answer, controls)
      }
    }))
    if (!cancelled && operation === clipboardOperation && epoch === followGeneration && key === historyScopeKey.value)
      await navigator.clipboard.writeText(text.join('\n\n'))
  }
  const botTurns = computed(() => conversationTurns(BOT_CONVERSATION_ID))
  const quickDraft = ref('')
  const quickSending = ref(false)
  let quickRequest: { body: Submission; target?: string } | undefined
  const active = computed(() => !!selected.value && ACTIVE.includes(selected.value.status))
  const canContinue = computed(() => !!selected.value && RESUMABLE.includes(selected.value.status))
  function canContinueAnswer(run: AgentRun) {
    return !run.continuation_run_id && config.value?.configured &&
      selectedId.value === run.id && ['completed', 'cancelled', ...RESUMABLE].includes(run.status)
  }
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
    turns.value.some((run) => ACTIVE.includes(run.status) && transcripts.get(run.id)?.status === 'running'),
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
  function scheduleHistory() {
    if (historyTimer !== undefined || !historyQueue.size) return
    const epoch = followGeneration
    // A task boundary lets the latest completed turn paint before another old replay starts.
    historyTimer = setTimeout(() => {
      historyTimer = undefined
      if (epoch !== followGeneration) return
      const byId = new Map(runs.value.map(run => [run.id, run]))
      const ordered = [...historyQueue].sort((a, b) => {
        const left = byId.get(a), right = byId.get(b)
        return Number(right?.conversation_id === conversationId.value) - Number(left?.conversation_id === conversationId.value) ||
          (right?.created_at ?? '').localeCompare(left?.created_at ?? '') ||
          (right?.archive_index ?? 0) - (left?.archive_index ?? 0)
      })
      for (const id of ordered) {
        if (historySlots.size >= 2) break
        historyQueue.delete(id)
        if (byId.has(id)) startFollowing(id, true)
      }
    }, 0)
  }
  /** Live runs bypass the bounded history queue, including Classic's independent Bot preview. */
  function follow(runId: string) {
    requestedInGeneration.add(runId)
    const live = ACTIVE.includes(runs.value.find(run => run.id === runId)?.status ?? '')
    const pending = following.get(runId)
    if (pending) {
      if (live) {
        replayedHistory.add(transcript(runId))
        if (historySlots.delete(pending)) scheduleHistory()
      }
      return
    }
    if (live) {
      historyQueue.delete(runId)
      startFollowing(runId, false)
    } else {
      historyQueue.add(runId)
      scheduleHistory()
    }
  }
  /** Follows a run's AG-UI stream; idempotent and resumable from the durable cursor. */
  function startFollowing(runId: string, history: boolean) {
    if (following.has(runId)) return
    const run = runs.value.find((item) => item.id === runId)
    const live = ACTIVE.includes(run?.status ?? '')
    const controller = new AbortController()
    following.set(runId, controller)
    const epoch = generation
    const displayEpoch = followGeneration
    const value = transcript(runId)
    if (live || ['finished', 'error'].includes(value.status)) replayedHistory.add(value)
    if (history) {
      historySlots.add(controller)
      historyLoading.add(runId)
    }
    void (async () => {
      try {
        if (value.cursor === 0) {
          try {
            const restored = await display(runId, controller.signal)
            if (controller.signal.aborted || displayEpoch !== followGeneration || epoch !== generation) return
            Object.assign(value, restored)
            replayedHistory.add(value)
            transcriptRevision.value++
          } catch (error) {
            if (controller.signal.aborted || (error instanceof DOMException && error.name === 'AbortError')) return
            // The original replay remains the recovery path for an unavailable snapshot.
          }
        }
        await followRun(value, controller.signal, () => {
          if (run?.conversation_id === conversationId.value && epoch === generation && displayEpoch === followGeneration && !controller.signal.aborted)
            transcriptRevision.value++
        })
        if (controller.signal.aborted || displayEpoch !== followGeneration || epoch !== generation) return
        replayedHistory.add(value)
        if (run?.conversation_id === conversationId.value) streamError.value = null
        if (live && value.status === 'finished')
          openRequestedProject(value)
      } catch (error) {
        if (run?.conversation_id === conversationId.value && !controller.signal.aborted && epoch === generation && displayEpoch === followGeneration && !isRestartNoise(error)) {
          replayedHistory.add(value)
          streamError.value = error instanceof Error ? error : new Error(String(error))
        }
      } finally {
        if (following.get(runId) === controller) {
          following.delete(runId)
          historyLoading.delete(runId)
        }
        historySlots.delete(controller)
        if (displayEpoch === followGeneration) scheduleHistory()
      }
    })()
  }
  function stopFollowing() {
    followGeneration++
    followingRevision.value++
    clearTimeout(historyTimer)
    historyTimer = undefined
    historyQueue.clear()
    requestedInGeneration.clear()
    historySlots.clear()
    historyLoading.clear()
    for (const controller of historyRequests) controller.abort()
    historyRequests.clear()
    for (const controller of following.values()) controller.abort()
    following.clear()
  }
  // New runs in the open conversation (continuations, OpenUI actions) start streaming on arrival.
  watch(
    () => turns.value.map((run) => run.id + run.status),
    () => {
      const branch = new Set(turns.value.map(run => run.id))
      const obsolete = (id: string) => !branch.has(id) &&
        runs.value.some(run => run.id === id && run.conversation_id === conversationId.value)
      for (const id of historyQueue) if (obsolete(id)) historyQueue.delete(id)
      for (const [id, controller] of following) if (obsolete(id)) {
        controller.abort()
        following.delete(id)
        historySlots.delete(controller)
        historyLoading.delete(id)
      }
      for (const run of [...turns.value].reverse()) {
        const value = transcripts.get(run.id)
        const wanted = requestedHistory.has(run.id) || turns.value.slice(-3).some(item => item.id === run.id)
        if (ACTIVE.includes(run.status) || (wanted && (!value || value.status === 'running' || value.status === 'idle'))) follow(run.id)
      }
      scheduleHistory()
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
    const [configuration, settings] = await Promise.all([
      api().GET('/api/v1/agent/profiles'),
      api().GET('/api/v1/settings'),
      runState.start(),
    ])
    if (epoch !== generation) return
    if (revision === configurationRevision) applyProfiles(unwrap(configuration))
    webSearchEnabled.value = unwrap(settings).agent_web_search ?? true
  }
  async function openConversation(id: string) {
    if (id === BOT_CONVERSATION_ID) homeScope.sessions.add(BOT_CONVERSATION_ID)
    if (conversationId.value !== id) {
      // Keep durable transcripts, release display streams from the previous conversation.
      // Background tasks continue through the workspace event subscription.
      stopFollowing()
      requestedHistory.clear()
      historyFirstId.value = ''
      submittedRunId.value = ''
      deepSearch.value = false
      references.value = []
      attachments.value = []
      pendingSubmission = undefined
      pendingInputTarget = undefined
      freshContext = false
    }
    conversationId.value = id
    streamError.value = null
    const list = turns.value
    selectedId.value = list.at(-1)?.id || ''
    // The viewport opens at the newest turn; queue its history ahead of older replay streams.
    for (const run of [...list].reverse())
      if (ACTIVE.includes(run.status) || list.slice(-3).some(item => item.id === run.id)) follow(run.id)
    if (id === BOT_CONVERSATION_ID) void useBot().markAllRead().catch(() => undefined)
    composerFocus.value++
  }
  async function openBot() {
    if (workshopTaskId.value) workshopTaskId.value = ''
    await openConversation(BOT_CONVERSATION_ID)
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
  async function postMessage(body: Submission, scope: AgentScope | null, inputTarget?: string) {
    if (inputTarget) return unwrap(await api().POST('/api/v1/agent/runs/{run_id}/inputs', {
      params: { path: { run_id: inputTarget } }, headers: scopeHeader(scope),
      body: { request_id: body.request_id, prompt: body.prompt, new_intent: false },
    }))
    return unwrap(await api().POST('/api/v1/agent/runs', { body, headers: scopeHeader(scope) }))
  }

  // The Classic composer targets bot-main independently of the selected project chat and its draft.
  async function sendQuickMessage() {
    const prompt = quickDraft.value.trim()
    if (!prompt || quickSending.value) return
    quickSending.value = true
    const epoch = generation
    try {
      if (quickRequest?.body.prompt !== prompt) {
        const previous = botTurns.value.at(-1)
        let target: string | undefined
        if (previous && (ACTIVE.includes(previous.status) || RESUMABLE.includes(previous.status))) {
          const latest = unwrap(await api().GET('/api/v1/agent/runs/{run_id}', {
            params: { path: { run_id: previous.id } }, headers: scopeHeader('home'),
          }))
          if (ACTIVE.includes(latest.status) || RESUMABLE.includes(latest.status)) target = latest.id
        }
        quickRequest = { body: {
          request_id: crypto.randomUUID(), prompt, conversation_id: BOT_CONVERSATION_ID,
          web_mode: webSearchEnabled.value ? 'search' : 'off',
        }, target }
      }
      const run = await postMessage(quickRequest.body, 'home', quickRequest.target)
      quickRequest = undefined
      if (quickDraft.value.trim() === prompt) quickDraft.value = ''
      if (epoch === generation) {
        runState.upsert(run, 'home')
        follow(run.id)
      }
    } finally {
      quickSending.value = false
    }
  }
  async function submit(prompt: string, replay?: AgentRun, intent: SubmitIntent = 'message') {
    if (!prompt.trim() || submitting.value || savingModel.value) return
    const epoch = generation
    const origin = conversationId.value
    const scope = conversationScope.value
    const global = scope !== null
    const taskId = scope === 'modelops' ? workshopTaskId.value : ''
    const focus = composerFocus.value
    const inOrigin = () =>
      epoch === generation && origin === conversationId.value && focus === composerFocus.value
    const previous = selected.value?.conversation_id === origin ? selected.value : undefined
    const preferred = preferredModel.value
    const web: WebMode = webSearchEnabled.value &&
      (replay ? replay.web_mode === 'deep_search' : deepSearch.value) ? 'deep_search' : 'search'
    const direct = intent === 'recommendation'
    const canAddInput = intent === 'message' && !freshContext && !replay && !references.value.length && !attachments.value.length &&
      (!previous || (previous.web_mode === 'deep_search') === (web === 'deep_search'))
    submitting.value = true
    try {
      const retry = intent === pendingIntent && pendingSubmission?.prompt === prompt.trim() &&
        (pendingSubmission.web_mode ?? 'off') === web &&
        (pendingSubmission.replaces_run_id ?? null) === (replay?.id ?? null)
        ? pendingSubmission : undefined
      let inputTarget = retry ? pendingInputTarget : undefined
      const submission: components['schemas']['AgentRunCreate'] =
        retry ?? {
          request_id: crypto.randomUUID(),
          prompt: prompt.trim(),
          ...(global
            ? { observation_id: null, experiment_id: null }
            : replay
              ? {
                  observation_id: replay.observation_id ?? null,
                  experiment_id: replay.experiment_id ?? null,
                }
              : contextSelection()),
          conversation_id: origin || null,
          replaces_run_id: replay?.id ?? null,
          web_mode: web,
          references: global || direct
            ? []
            : replay
              ? (replay.references ?? []).map((item) => ({
                  type: item.type as Reference['type'],
                  id: String(item.id),
                  experiment_id: ['material', 'trial_plot'].includes(String(item.type))
                    ? String(item.parent_id ?? '') || undefined : undefined,
                }))
              : references.value.map((item) => ({
                  type: item.type,
                  id: item.id,
                  experiment_id: item.type === 'material' ? item.parent_id : undefined,
                })),
          attachment_ids: direct ? [] : replay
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
          ...(taskId ? { task_id: taskId } : {}),
        }
      await workbench.flushDraft()
      if (!inOrigin()) return
      if (!retry) {
        // Local status can lag the event stream (e.g. right after a cancel); confirm before routing.
        if (intent === 'message' && previous && (ACTIVE.includes(previous.status) || RESUMABLE.includes(previous.status))) {
          const latest = unwrap(
            await api().GET('/api/v1/agent/runs/{run_id}', {
              params: { path: { run_id: previous.id } },
            }),
          )
          if (epoch !== generation) return
          runState.upsert(latest, scope)
          if (
            canAddInput &&
            (ACTIVE.includes(latest.status) ||
              (RESUMABLE.includes(latest.status) &&
                ((!latest.model_selection && !preferred) ||
                  modelKey(latest.model_selection) === modelKey(submission.model_selection))))
          ) {
            inputTarget = latest.id
          }
        }
        if (inOrigin()) {
          pendingIntent = intent
          pendingSubmission = submission
          pendingInputTarget = inputTarget
        }
      }
      const run = await postMessage(submission, scope, inputTarget)
      if (epoch !== generation) return
      runState.upsert(run, scope)
      if (!runState.sessionRecords.some((item) => item.id === run.conversation_id))
        void runState.reloadSessions()
      if (!inOrigin()) return true
      pendingSubmission = undefined
      pendingInputTarget = undefined
      freshContext = false
      if (!replay && !direct) {
        references.value = []
        attachments.value = []
      }
      if (inputTarget && run.id === inputTarget) {
        await refresh()
        return true
      }
      conversationId.value = run.conversation_id
      submittedRunId.value = run.id
      draftModel.value = ''
      selectedId.value = run.id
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
  async function continueRun(answer = false) {
    if (!selected.value || submitting.value || savingModel.value ||
        !(answer ? canContinueAnswer(selected.value) : canContinue.value)) return
    const epoch = generation
    const focus = composerFocus.value
    const scope = conversationScope.value
    submitting.value = true
    try {
      const predecessor = selectedId.value
      const intent = JSON.stringify([predecessor, answer])
      const requestId = pendingContinues.get(intent) || crypto.randomUUID()
      pendingContinues.set(intent, requestId)
      const run = unwrap(
        await api().POST('/api/v1/agent/runs/{run_id}:continue', {
          params: { path: { run_id: predecessor } },
          body: { request_id: requestId, answer },
        }),
      )
      pendingContinues.delete(intent)
      if (epoch !== generation) return
      runState.upsert(run, scope)
      if (focus === composerFocus.value) {
        submittedRunId.value = run.id
        selectedId.value = run.id
        follow(run.id)
      }
    } finally {
      submitting.value = false
    }
  }
  /** Answer the tool calls a run left for the user's decision; the successor resumes them. */
  async function resolveApproval(run: AgentRun, approved: boolean) {
    if (submitting.value || run.status !== 'waiting_approval' || !run.pending_approvals?.length) return
    const epoch = generation
    const scope = conversationScope.value
    submitting.value = true
    try {
      const intent = JSON.stringify([run.id, 'approve', approved])
      const requestId = pendingContinues.get(intent) || crypto.randomUUID()
      pendingContinues.set(intent, requestId)
      const next = unwrap(
        await api().POST('/api/v1/agent/runs/{run_id}:approve', {
          params: { path: { run_id: run.id } },
          body: {
            request_id: requestId,
            decisions: run.pending_approvals.map((item) => ({ tool_call_id: item.tool_call_id, approved })),
          },
        }),
      )
      pendingContinues.delete(intent)
      if (epoch !== generation) return
      runState.upsert(next, scope)
      selectedId.value = next.id
      follow(next.id)
    } finally {
      submitting.value = false
    }
  }
  async function reconnect() {
    stopFollowing()
    for (const run of [...turns.value].reverse())
      if (ACTIVE.includes(run.status) || requestedHistory.has(run.id) || turns.value.slice(-3).some(item => item.id === run.id)) follow(run.id)
  }
  async function newTask() {
    stopFollowing()
    requestedHistory.clear()
    historyFirstId.value = ''
    submittedRunId.value = ''
    selectedId.value = ''
    conversationId.value = ''
    draftModel.value = ''
    deepSearch.value = false
    pendingSubmission = undefined
    pendingInputTarget = undefined
    freshContext = false
    streamError.value = null
    references.value = []
    attachments.value = []
    composerFocus.value++
  }
  /** The newest CV conversation of a task, if any. */
  function taskConversation(conversationIds: string[]) {
    return sessions.value.find((run) => conversationIds.includes(run.conversation_id))?.conversation_id
  }
  /** Enter the model workshop: remember the main conversation and show the task's CV conversation. */
  async function enterWorkshop(taskId: string, conversationIds: string[] = []) {
    if (!workshopTaskId.value && !workshopConversation.value) mainConversationId = conversationId.value
    workshopTaskId.value = taskId
    const target = taskConversation(conversationIds)
    if (target) await openConversation(target)
    else await newTask()
  }
  /** Leave the workshop and restore the conversation that was open before. */
  async function leaveWorkshop() {
    if (!workshopTaskId.value) return
    workshopTaskId.value = ''
    const target = mainConversationId
    mainConversationId = ''
    if (target && runs.value.some((run) => run.conversation_id === target)) await openConversation(target)
    else await newTask()
  }
  async function reset() {
    generation++
    stopFollowing()
    transcripts.clear()
    turnViews.clear()
    surfaceViews.clear()
    // Clear the old scope before a mounted QuickChat can react to followingRevision.
    void newTask()
    runs.value = []
    runState.reset()
    config.value = null
    deepseekTtsAvailable.value = false
    modelChoices.value = []
  }
  async function saveProfiles(value: components['schemas']['AgentProfilesWrite']) {
    const profiles = unwrap(await api().PUT('/api/v1/agent/profiles', { body: value }))
    configurationRevision++
    applyProfiles(profiles)
    return profiles
  }
  async function patchSession(id: string, body: components['schemas']['SessionPatch']) {
    const epoch = generation
    const session = unwrap(
      await api().PATCH('/api/v1/agent/sessions/{session_id}', {
        params: { path: { session_id: id } },
        body,
      }),
    )
    if (epoch === generation) runState.upsertSession(session)
  }
  async function rename(name: string, id = conversationId.value) {
    if (id && name.trim()) await patchSession(id, { title: name.trim().slice(0, 120), move: false })
  }
  async function deleteConversation(id: string) {
    if (id === BOT_CONVERSATION_ID) return
    unwrap(
      await api().DELETE('/api/v1/agent/sessions/{session_id}', {
        params: { path: { session_id: id } },
      }),
    )
    runState.sessionRecords = runState.sessionRecords.filter((item) => item.id !== id)
    if (conversationId.value === id) await newTask()
  }
  async function regenerateTitle(id: string) {
    const epoch = generation
    const result = unwrap(
      await api().POST('/api/v1/agent/sessions/{session_id}/title:generate', {
        params: { path: { session_id: id }, query: { wait: true } },
      }),
    )
    if (epoch !== generation) return
    if (result.session) runState.upsertSession(result.session)
    else if (result.scheduled) throw new Error(t('titleGenerationFailed'))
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
    const focus = composerFocus.value
    const added = unwrap(
      await api().POST('/api/v1/agent/attachments', {
        headers: scopeHeader(conversationScope.value),
        body: { paths, conversation_id: conversationId.value || null },
      }),
    )
    if (focus === composerFocus.value) attachments.value = [...attachments.value, ...added]
  }
  async function attachBlob(name: string, blob: Blob) {
    const focus = composerFocus.value
    const id = conversationId.value
    const scope = conversationScope.value
    const buffer = new Uint8Array(await blob.arrayBuffer())
    let binary = ''
    for (let i = 0; i < buffer.length; i += 0x8000)
      binary += String.fromCharCode(...buffer.subarray(i, i + 0x8000))
    const added = unwrap(
      await api().POST('/api/v1/agent/attachments:upload', {
        headers: scopeHeader(scope),
        body: {
          name,
          media_type: blob.type || 'application/octet-stream',
          data_base64: btoa(binary),
          conversation_id: id || null,
        },
      }),
    )
    if (focus === composerFocus.value) attachments.value = [...attachments.value, added]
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
      if (conversationId.value !== run.conversation_id) await select(run)
      freshContext = true
    }
    useWorkbenchMode().change(action === 'takeover' ? 'classic' : 'agentic')
    if (action === 'takeover') workbench.openDocument('map')
  }
  return {
    transcriptRevision,
    followingRevision,
    historyScopeKey,
    historyReady,
    hasOlderHistory,
    loadOlderHistory,
    requestHistory,
    revealHistory,
    turnView,
    surfaceView,
    searchHistory,
    copyAnswer,
    copyConversation,
    cancelHistoryCopy,
    runs,
    sessions,
    conversations,
    turns,
    visibleTurns,
    botTurns,
    quickDraft,
    quickSending,
    sendQuickMessage,
    follow,
    transcripts,
    transcript,
    title,
    rename,
    selectedId,
    submittedRunId,
    conversationId,
    selected,
    config,
    composerModel,
    modelChoices,
    chooseModel,
    savingModel,
    submitting,
    cancelling,
    pausing,
    canContinue,
    canContinueAnswer,
    active,
    isBotConversation,
    globalConversation,
    workshopConversation,
    workshopTaskId,
    conversationScope,
    enterWorkshop,
    leaveWorkshop,
    streaming,
    streamError,
    references,
    attachments,
    reasoningEffort,
    deepSearch,
    webSearchEnabled,
    deepseekTtsAvailable,
    useSelection,
    sort,
    composerFocus,
    refresh,
    select,
    openConversation,
    openBot,
    submit,
    cancel,
    pause,
    continueRun,
    resolveApproval,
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
