import { defineStore, storeToRefs } from 'pinia'
import { computed, reactive, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, BOT_MAIN_SESSION_ID, homeScope, scopeHeader, unwrap, type AgentScope } from '../api/client'
import { t } from '../app/i18n'
import { useWorkbench } from './workbench'
import { useRuns } from './runs'
import { useBot } from './bot'
import { useWorkbenchMode } from './mode'
import { emptyTranscript, followRun, type Block, type Transcript } from '../agentic/agui'
import { isRestartNoise } from '../shell/restartQuiet'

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
  const following = new Map<string, AbortController>()
  const streamError = ref<Error | null>(null)
  const references = ref<Reference[]>([]),
    attachments = ref<Attachment[]>([]),
    reasoningEffort = ref<ReasoningEffort>('default'),
    deepSearch = ref(false),
    webSearchEnabled = ref(true),
    deepseekTtsAvailable = ref(false),
    useSelection = ref(true),
    sort = ref<SortMode>(savedSort())
  const modelChoices = ref<ProfilesView['available_models']>([])
  const draftModel = ref('')
  const savingModels = reactive(new Set<string>())
  const savingModel = computed(() => savingModels.has(conversationId.value))
  const preferredModel = computed(() => {
    const id = conversationId.value
    if (!id) return draftModel.value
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
    reasoningEffort.value = 'default'
    pendingSubmission = undefined
    pendingInputTarget = undefined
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
    const run = runs.value.find((item) => item.id === runId)
    const live = ACTIVE.includes(run?.status ?? '')
    const controller = new AbortController()
    following.set(runId, controller)
    const epoch = generation
    const value = transcript(runId)
    void (async () => {
      try {
        await followRun(value, controller.signal)
        if (run?.conversation_id === conversationId.value) streamError.value = null
        if (live && value.status === 'finished' && !controller.signal.aborted)
          openRequestedProject(value)
      } catch (error) {
        if (run?.conversation_id === conversationId.value && !controller.signal.aborted && epoch === generation && !isRestartNoise(error))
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
  // New runs in the open conversation (continuations, OpenUI actions) start streaming on arrival.
  watch(
    () => turns.value.map((run) => run.id + run.status),
    () => {
      for (const run of turns.value) {
        const value = transcripts.get(run.id)
        if (!value || (['queued', 'running'].includes(run.status) && !following.has(run.id))) follow(run.id)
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
      submittedRunId.value = ''
      reasoningEffort.value = 'default'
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
    for (const run of list) follow(run.id)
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
    for (const run of turns.value) {
      following.get(run.id)?.abort()
      following.delete(run.id)
      follow(run.id)
    }
  }
  async function newTask() {
    submittedRunId.value = ''
    selectedId.value = ''
    conversationId.value = ''
    draftModel.value = ''
    reasoningEffort.value = 'default'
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
    await newTask()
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
    runs,
    sessions,
    conversations,
    turns,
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
