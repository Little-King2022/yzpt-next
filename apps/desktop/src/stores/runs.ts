import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { components } from '../api/schema'
import {
  api,
  BOT_MAIN_SESSION_ID,
  eventStream,
  homeScope,
  modelopsScope,
  SCOPE_HEADER,
  unwrap,
  type AgentScope,
} from '../api/client'
import { useWorkbench } from './workbench'
import { useBot } from './bot'

export const useRuns = defineStore('agent-runs', () => {
  type SessionRecord = components['schemas']['AgentSessionView']
  const runs = ref<components['schemas']['AgentRunView'][]>([])
  const controls = ref<components['schemas']['AgentControlView'][]>([])
  const artifacts = ref<Record<string, unknown>[]>([])
  const sessionRecords = ref<SessionRecord[]>([])
  const proposals = ref<components['schemas']['ProposalView'][]>([])
  const handoffs = ref<components['schemas']['HandoffView'][]>([])
  const folders = ref<components['schemas']['FolderView'][]>([])
  const events = ref<{ id: number; type: string; run_id: string; data: Record<string, unknown> }[]>(
    [],
  )
  const cursor = ref(0),
    workspaceId = ref(''),
    workspaceEpoch = ref(''),
    homeBinding = ref({ workspace_id: '', workspace_epoch: '' }),
    modelopsBinding = ref({ workspace_id: '', workspace_epoch: '' }),
    recommendationRevision = ref(0)
  /** Ids of global conversations merged into `runs` / `sessionRecords` while a project is open. */
  const homeSessionIds = ref<string[]>([])
  const homeJobs = ref<components['schemas']['JobView'][]>([])
  /** Ids of model-workshop conversations (CV Model Ops Agent), merged the same way. */
  const modelopsSessionIds = ref<string[]>([])
  let controller: AbortController | undefined
  let homeEvents: AbortController | undefined
  let modelopsEvents: AbortController | undefined
  let lifecycle = 0
  let homeTimer: ReturnType<typeof setTimeout> | undefined
  let modelopsTimer: ReturnType<typeof setTimeout> | undefined
  let homeRevision = 0
  let modelopsRevision = 0
  const versions = new Map<string, number>()
  const activeToolCalls = ref(new Map<string, Set<string>>())
  const taskRevisions = ref(new Map<string, number>())
  function trackTools(event: { event: string; data: unknown }) {
    if (!/^(tool\.|agent\.|subrun\.)/.test(event.event)) return
    const { run_id, toolCallId, status } = event.data as Record<string, unknown>
    if (typeof run_id !== 'string') return
    const related = [run_id], visited = new Set<string>()
    while (related.length) {
      const id = related.pop()!
      if (visited.has(id)) continue
      visited.add(id)
      taskRevisions.value.set(id, (taskRevisions.value.get(id) ?? 0) + 1)
      const parent = runs.value.find(run => run.id === id)?.parent_run_id
      if (parent) related.push(parent)
      for (const run of runs.value) if (run.continuation_run_id === id) related.push(run.id)
    }
    if (event.event.startsWith('agent.') && typeof status === 'string' && status !== 'running') {
      activeToolCalls.value.delete(run_id)
    } else if (typeof toolCallId === 'string') {
      const calls = activeToolCalls.value.get(run_id)
      if (event.event === 'tool.started') {
        if (calls) calls.add(toolCallId)
        else activeToolCalls.value.set(run_id, new Set([toolCallId]))
      } else if (event.event === 'tool.finished' || event.event === 'tool.failed') {
        calls?.delete(toolCallId)
        if (!calls?.size) activeToolCalls.value.delete(run_id)
      }
    }
  }
  function upsert(run: components['schemas']['AgentRunView'], scope: boolean | AgentScope | null = false) {
    if (scope === true || scope === 'home' || homeScope.sessions.has(run.conversation_id)) {
      homeRevision++
      homeScope.runs.add(run.id)
      homeScope.sessions.add(run.conversation_id)
      homeSessionIds.value = [...homeScope.sessions]
      scheduleHomeSync(lifecycle)
    } else if (scope === 'modelops' || modelopsScope.sessions.has(run.conversation_id)) {
      modelopsRevision++
      modelopsScope.runs.add(run.id)
      modelopsScope.sessions.add(run.conversation_id)
      modelopsSessionIds.value = [...modelopsScope.sessions]
      scheduleModelopsSync(lifecycle)
    }
    const index = runs.value.findIndex((item) => item.id === run.id)
    if (!run.context_usage?.window_tokens) {
      // A context event can arrive before the submission or status response reaches the store.
      const contextUsage = events.value.slice().reverse().find((item) =>
        item.run_id === run.id && item.type === 'context.updated',
      )?.data ?? runs.value[index]?.context_usage
      if (contextUsage?.window_tokens) run = { ...run, context_usage: contextUsage }
    }
    if (index < 0) runs.value.push(run)
    else runs.value[index] = run
  }
  function upsertSession(session: SessionRecord) {
    const index = sessionRecords.value.findIndex((item) => item.id === session.id)
    if (index < 0) sessionRecords.value.push(session)
    else if (sessionRecords.value[index].updated_at <= session.updated_at)
      sessionRecords.value[index] = session
  }
  function reconcileSessions(incoming: SessionRecord[]) {
    const prior = new Map(sessionRecords.value.map((record) => [record.id, record]))
    return incoming.map((record) => {
      const current = prior.get(record.id)
      return current && current.updated_at > record.updated_at ? current : record
    })
  }
  function dropHome() {
    artifacts.value = artifacts.value.filter((item) => !homeScope.runs.has(String(item.run_id)))
    controls.value = controls.value.filter((item) => !homeScope.runs.has(item.run_id))
    runs.value = runs.value.filter((item) => !homeScope.runs.has(item.id))
    sessionRecords.value = sessionRecords.value.filter((item) => !homeScope.sessions.has(item.id))
    homeScope.runs.clear()
    homeScope.sessions.clear()
    homeSessionIds.value = []
  }
  /** Run ids keep their scope tag: in-flight requests for a dropped run must still be routed. */
  function dropModelops() {
    artifacts.value = artifacts.value.filter((item) => !modelopsScope.runs.has(String(item.run_id)))
    controls.value = controls.value.filter((item) => !modelopsScope.runs.has(item.run_id))
    runs.value = runs.value.filter((item) => !modelopsScope.runs.has(item.id))
    sessionRecords.value = sessionRecords.value.filter((item) => !modelopsScope.sessions.has(item.id))
    modelopsScope.sessions.clear()
    modelopsSessionIds.value = []
  }
  function scheduleModelopsSync(generation: number) {
    clearTimeout(modelopsTimer)
    modelopsTimer = setTimeout(() => void syncModelops(generation).catch(() => undefined), 150)
  }
  /** Model-workshop conversations, independent of the open project. */
  async function syncModelops(generation = lifecycle) {
    clearTimeout(modelopsTimer)
    const revision = modelopsRevision
    const snapshot = unwrap(
      await api().GET('/api/v1/agent/snapshot', { headers: { [SCOPE_HEADER]: 'modelops' } }),
    )
    if (generation !== lifecycle || revision !== modelopsRevision) return
    const incomingSessions = reconcileSessions(snapshot.sessions ?? [])
    dropModelops()
    modelopsBinding.value = {
      workspace_id: snapshot.workspace_id,
      workspace_epoch: snapshot.workspace_epoch,
    }
    const incoming = snapshot.runs.filter((item) => !runs.value.some((run) => run.id === item.id))
    runs.value = [...runs.value, ...incoming]
    sessionRecords.value = [...sessionRecords.value, ...incomingSessions]
    for (const item of snapshot.runs) modelopsScope.runs.add(item.id)
    for (const item of snapshot.sessions || []) modelopsScope.sessions.add(item.id)
    modelopsSessionIds.value = [...modelopsScope.sessions]
    artifacts.value = [...artifacts.value, ...(snapshot.artifacts || [])]
    controls.value = [...controls.value, ...(snapshot.controls || [])]
    if (!modelopsEvents) {
      modelopsEvents = new AbortController()
      void eventStream((event) => {
        if (generation !== lifecycle) return
        trackTools(event)
        if (event.event === 'context.updated' || /^(agent\.|session\.|subrun\.|control\.)/.test(event.event))
          scheduleModelopsSync(generation)
      }, modelopsEvents.signal, String(snapshot.cursor), undefined, 'modelops')
    }
  }
  function handleBotEvent(kind: string, data: unknown) {
    const bot = useBot()
    bot.scheduleRefresh()
    void bot.loadDelegations().catch(() => undefined)
    if (kind === 'bot.notification' && data && typeof data === 'object') {
      const note = data as Partial<components['schemas']['BotNotificationView']>
      if (document.hidden && note.title) {
        void window.yzpt?.app.notify?.({
          title: note.title,
          body: note.preview || '',
        })
      }
    }
  }
  function scheduleHomeSync(generation: number) {
    clearTimeout(homeTimer)
    homeTimer = setTimeout(() => void syncHome(generation).catch(() => undefined), 150)
  }
  /** The home workspace keeps its own event cursor while a project is open. */
  async function syncHome(generation: number) {
    clearTimeout(homeTimer)
    if (!useWorkbench().workspace.path) return
    const revision = homeRevision
    const snapshot = unwrap(
      await api().GET('/api/v1/agent/snapshot', { headers: { [SCOPE_HEADER]: 'home' } }),
    )
    if (generation !== lifecycle || revision !== homeRevision) return
    homeBinding.value = { workspace_id: snapshot.workspace_id, workspace_epoch: snapshot.workspace_epoch }
    const incomingSessions = reconcileSessions(snapshot.sessions ?? [])
    dropHome()
    homeScope.sessions.add(BOT_MAIN_SESSION_ID)
    const incoming = snapshot.runs.filter((item) => !runs.value.some((run) => run.id === item.id))
    runs.value = [...runs.value, ...incoming]
    sessionRecords.value = [...sessionRecords.value, ...incomingSessions]
    for (const item of snapshot.runs) homeScope.runs.add(item.id)
    for (const item of snapshot.sessions || []) homeScope.sessions.add(item.id)
    homeSessionIds.value = [...homeScope.sessions]
    artifacts.value = [...artifacts.value, ...(snapshot.artifacts || [])]
    controls.value = [...controls.value, ...(snapshot.controls || [])]
    homeJobs.value = snapshot.jobs
    if (!homeEvents) {
      homeEvents = new AbortController()
      void eventStream((event) => {
        if (generation !== lifecycle) return
        trackTools(event)
        if (event.event.startsWith('bot.')) {
          handleBotEvent(event.event, event.data)
          scheduleHomeSync(generation)
        } else if (event.event.startsWith('job.')) {
          const job = event.data as components['schemas']['JobView']
          const index = homeJobs.value.findIndex((item) => item.id === job.id)
          if (index < 0) homeJobs.value.push(job)
          else homeJobs.value[index] = job
        } else if (event.event === 'context.updated' || /^(agent\.|session\.|subrun\.|control\.)/.test(event.event)) {
          scheduleHomeSync(generation)
        }
      }, homeEvents.signal, String(snapshot.cursor), undefined, 'home')
    }
  }
  function stop() {
    lifecycle++
    activeToolCalls.value.clear()
    taskRevisions.value.clear()
    clearTimeout(homeTimer)
    clearTimeout(modelopsTimer)
    controller?.abort()
    controller = undefined
    homeEvents?.abort()
    homeEvents = undefined
    modelopsEvents?.abort()
    modelopsEvents = undefined
  }
  async function start() {
    stop()
    const generation = lifecycle
    const snapshot = unwrap(await api().GET('/api/v1/agent/snapshot'))
    if (generation !== lifecycle) return
    const incomingSessions = reconcileSessions(snapshot.sessions ?? [])
    dropHome()
    // Workshop conversations never come from this snapshot: keep them (and their routing) until
    // syncModelops replaces them, so a reconnect does not blank the open workshop conversation.
    const workshop = (id: string) => modelopsScope.runs.has(id)
    runs.value = [...snapshot.runs, ...runs.value.filter((item) => workshop(item.id))]
    controls.value = [...(snapshot.controls || []), ...controls.value.filter((item) => workshop(item.run_id))]
    artifacts.value = [
      ...(snapshot.artifacts || []),
      ...artifacts.value.filter((item) => workshop(String(item.run_id))),
    ]
    sessionRecords.value = [
      ...incomingSessions,
      ...sessionRecords.value.filter((item) => modelopsScope.sessions.has(item.id)),
    ]
    proposals.value = snapshot.proposals || []
    handoffs.value = snapshot.handoffs || []
    folders.value = (snapshot.folders || []) as components['schemas']['FolderView'][]
    // Recover domain changes missed while the renderer was disconnected.
    const workbench = useWorkbench()
    const home = !workbench.workspace.path
    if (home) workbench.jobs = snapshot.jobs
    const latestRevision = Math.max(
      0,
      ...proposals.value
        .filter((item) => item.observation_id === workbench.observationId)
        .map((item) => item.applied_revision || 0),
    )
    if (latestRevision) await workbench.syncSavedPlots(workbench.observationId, latestRevision)
    if (generation !== lifecycle) return
    cursor.value = snapshot.cursor
    workspaceId.value = snapshot.workspace_id
    workspaceEpoch.value = snapshot.workspace_epoch
    if (!workbench.workspace.path) {
      homeBinding.value = { workspace_id: snapshot.workspace_id, workspace_epoch: snapshot.workspace_epoch }
      homeScope.sessions.add(BOT_MAIN_SESSION_ID)
      for (const item of snapshot.sessions || []) homeScope.sessions.add(item.id)
      for (const item of snapshot.runs || []) homeScope.runs.add(item.id)
      homeSessionIds.value = [...homeScope.sessions]
    }
    recommendationRevision.value++
    events.value = []
    versions.clear()
    void useBot().refreshOverview().catch(() => undefined)
    void useBot().loadDelegations().catch(() => undefined)
    void useBot().loadSchedules().catch(() => undefined)
    await syncHome(generation).catch(() => undefined)
    if (generation !== lifecycle) return
    await syncModelops(generation).catch(() => undefined)
    if (generation !== lifecycle) return
    controller = new AbortController()
    void eventStream(
      (event) => {
        if (generation !== lifecycle) return
        if (event.event === 'workspace.changed') {
          void useWorkbench().perform(start)
          return
        }
        if (event.event.startsWith('bot.')) {
          handleBotEvent(event.event, event.data)
        }
        const id = Number(event.id)
        if (!Number.isSafeInteger(id) || id <= cursor.value) return
        cursor.value = id
        const payload = event.data as Record<string, unknown>
        if (payload.workspace_id && payload.workspace_id !== workspaceId.value) return
        trackTools(event)
        if (home && event.event.startsWith('job.'))
          workbench.acceptJobEvent(event.event, event.data as components['schemas']['JobView'])
        const runId = typeof payload.run_id === 'string' ? payload.run_id : ''
        if (
          event.event === 'domain.changed' &&
          (payload.operation === 'dataset.order' || payload.operation === 'layer.order') &&
          payload.observation_id === useWorkbench().observationId
        )
          void useWorkbench().perform(useWorkbench().refreshData)
        if (
          event.event === 'domain.changed' &&
          typeof payload.observation_id === 'string' &&
          typeof payload.revision === 'number'
        )
          void useWorkbench().perform(() =>
            useWorkbench().syncSavedPlots(
              payload.observation_id as string,
              payload.revision as number,
            ),
          )
        if (event.event.startsWith('proposal.') && typeof payload.id === 'string') {
          const proposal = payload as unknown as components['schemas']['ProposalView']
          const index = proposals.value.findIndex((item) => item.id === proposal.id)
          if (index < 0) proposals.value.push(proposal)
          else if (proposals.value[index].version < proposal.version)
            proposals.value[index] = proposal
          if (proposal.state === 'applied' && proposal.applied_revision != null)
            void useWorkbench().perform(() =>
              useWorkbench().syncSavedPlots(proposal.observation_id, proposal.applied_revision!),
            )
        }
        if (event.event === 'manual.operation' && typeof payload.active === 'boolean') {
          const handoff = payload as unknown as components['schemas']['HandoffView']
          const index = handoffs.value.findIndex((item) => item.id === handoff.id)
          if (index < 0) handoffs.value.push(handoff)
          else handoffs.value[index] = handoff
        }
        if (event.event === 'artifact.created' && typeof payload.id === 'string') {
          const index = artifacts.value.findIndex((item) => item.id === payload.id)
          if (index < 0) artifacts.value.push(payload)
          else artifacts.value[index] = payload
        }
        if (event.event === 'session.updated' && typeof payload.id === 'string') {
          upsertSession(payload as unknown as SessionRecord)
        }
        if (['domain.changed', 'artifact.created', 'job.finished', 'job.created'].includes(event.event) ||
          (event.event === 'manual.operation' && payload.operation === 'plots.save'))
          recommendationRevision.value++
        if (!runId) return
        if (event.event === 'context.updated') {
          const run = runs.value.find((item) => item.id === runId)
          if (run) run.context_usage = payload
        }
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
            ...(typeof payload.successor_run_id === 'string' ? [payload.successor_run_id] : []),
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
      `/api/v1/events?workspace_epoch=${encodeURIComponent(snapshot.workspace_epoch)}`,
      home ? 'home' : undefined,
    )
  }
  async function reloadSessions() {
    const generation = lifecycle
    const own = unwrap(await api().GET('/api/v1/agent/sessions'))
    if (generation !== lifecycle) return
    sessionRecords.value = [
      ...reconcileSessions(own),
      ...sessionRecords.value.filter(
        (item) => homeScope.sessions.has(item.id) || modelopsScope.sessions.has(item.id),
      ),
    ]
  }
  function reset() {
    stop()
    homeScope.runs.clear()
    homeScope.sessions.clear()
    homeSessionIds.value = []
    homeJobs.value = []
    modelopsScope.runs.clear()
    modelopsScope.sessions.clear()
    modelopsSessionIds.value = []
    runs.value = []
    controls.value = []
    events.value = []
    artifacts.value = []
    sessionRecords.value = []
    proposals.value = []
    handoffs.value = []
    folders.value = []
    cursor.value = 0
    workspaceId.value = workspaceEpoch.value = ''
    homeBinding.value = { workspace_id: '', workspace_epoch: '' }
    modelopsBinding.value = { workspace_id: '', workspace_epoch: '' }
  }
  return {
    runs,
    activeToolCalls,
    taskRevisions,
    controls,
    artifacts,
    sessionRecords,
    proposals,
    handoffs,
    folders,
    reloadSessions,
    homeSessionIds,
    homeJobs,
    modelopsSessionIds,
    syncModelops,
    events,
    cursor,
    workspaceId,
    workspaceEpoch,
    homeBinding,
    modelopsBinding,
    recommendationRevision,
    upsert,
    upsertSession,
    start,
    stop,
    reset,
  }
})
