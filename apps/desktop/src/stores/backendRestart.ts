import { defineStore, getActivePinia } from 'pinia'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { isRestartNoise, setRestartQuiet } from '../shell/restartQuiet'
import { useAgentic, type PanelTab } from '../agentic/workspace'
import type { WorkbenchMode } from '../workbench/mode'
import { useAgent } from './agent'
import { useWorkbenchMode } from './mode'
import { repairActive, useRepairs } from './repairs'
import { useRuns } from './runs'
import { useWorkbench } from './workbench'

/** Planned restart pushed by the Electron supervisor (see electron/main/backend.ts). */
export interface BackendRestartSignal {
  id: string
  state: 'down' | 'up' | 'failed'
  outcome?: 'applied' | 'rolled_back' | 'rejected'
  message?: string
  startedAt: number
  updatedAt: number
}

/**
 * idle → down (supervisor applies and verifies) → reconnecting → restoring → idle, or → result
 * when the repair was rolled back, or → failed when no backend came back.
 */
export type RestartStage = 'idle' | 'down' | 'reconnecting' | 'restoring' | 'result' | 'failed'
export type RestartFailure = 'backend' | 'reconnect' | 'timeout'

/** The supervisor's own deadlines add up to well under this. */
const DOWN_TIMEOUT = 12 * 60_000
const RECONNECT_ATTEMPTS = 4
const RECONNECT_DELAY = 1500
/** Late failures of requests sent before the restart stay quiet a little longer. */
const QUIET_GRACE = 5000
const SETTLE_TIMEOUT = 6000

interface ScrollMark {
  element: Element
  top: number
  left: number
  pinned: boolean
}

interface InterfaceSnapshot {
  workspacePath: string | null
  mode: WorkbenchMode
  libraryOpen: boolean
  modelopsOpen: boolean
  narrowTab: 'conversation' | 'evidence'
  panel: {
    tab: PanelTab
    panelOpen: boolean
    panelMaximized: boolean
    document: ReturnType<typeof useAgentic>['document']
    selectedTask: { runId: string; id: string } | null
  }
  conversationId: string
  selectedRunId: string
  tableDocument: ReturnType<typeof useWorkbench>['tableDocument']
  focusedJobId: string
  selectedIds: string[]
  workshop: {
    selectedTaskId: string
    section: string
    view: string
    overviewSub: string
    trainingSub: string
  } | null
  scroll: ScrollMark[]
  focus: HTMLElement | null
}

const delay = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
const frame = () => new Promise((resolve) => requestAnimationFrame(() => resolve(undefined)))

function readScroll(): ScrollMark[] {
  const root = document.querySelector('.app-shell')
  if (!root) return []
  const marks: ScrollMark[] = []
  for (const element of root.querySelectorAll('*')) {
    if (element.scrollHeight <= element.clientHeight && element.scrollWidth <= element.clientWidth) continue
    const top = element.scrollTop,
      left = element.scrollLeft
    // Conversations follow new content while the reader stays at the end.
    const pinned = element.matches('.messages') && element.scrollHeight - top - element.clientHeight < 64
    if (top || left || pinned) marks.push({ element, top, left, pinned })
  }
  return marks
}

function writeScroll(marks: ScrollMark[]) {
  for (const mark of marks) {
    if (!mark.element.isConnected) continue
    const top = mark.pinned ? mark.element.scrollHeight : mark.top
    if (mark.element.scrollTop !== top) mark.element.scrollTop = top
    if (mark.element.scrollLeft !== mark.left) mark.element.scrollLeft = mark.left
  }
}

async function workshopStore() {
  // The workshop store is created by its views; never create it only to restore it.
  if (!getActivePinia()?.state.value.modelops) return undefined
  const { useModelops } = await import('./modelops')
  return useModelops()
}

/**
 * The backend goes down while a repair is applied. Keep the interface mounted under a full-window
 * overlay, keep expected failures quiet, reconnect without resetting the views, and put back what
 * the user had open.
 */
export const useBackendRestart = defineStore('backend-restart', () => {
  const stage = ref<RestartStage>('idle'),
    signal = shallowRef<BackendRestartSignal | null>(null),
    failure = ref<RestartFailure | null>(null),
    failureMessage = ref(''),
    startedAt = ref(0)
  let snapshot: InterfaceSnapshot | null = null
  let unsubscribe: (() => void) | undefined
  let watchdog: ReturnType<typeof setTimeout> | undefined
  let reconnecting: Promise<void> | undefined
  let attempt = 0

  const covering = computed(() => stage.value !== 'idle')
  const outcome = computed(() => signal.value?.outcome)
  const repairs = useRepairs()
  // Mutations refused by the maintenance fence can land just before the backend goes down.
  watch(
    () => repairActive(repairs.active?.phase),
    (active) => setRestartQuiet({ draining: active }),
    { immediate: true },
  )

  function capture(): InterfaceSnapshot {
    const workbench = useWorkbench(),
      mode = useWorkbenchMode(),
      panel = useAgentic(),
      agent = useAgent()
    const pinia = getActivePinia()?.state.value.modelops as Record<string, unknown> | undefined
    return {
      workspacePath: workbench.workspace.path,
      mode: mode.mode,
      libraryOpen: mode.libraryOpen,
      modelopsOpen: mode.modelopsOpen,
      narrowTab: mode.narrowTab,
      panel: {
        tab: panel.tab,
        panelOpen: panel.panelOpen,
        panelMaximized: panel.panelMaximized,
        document: panel.document,
        selectedTask: panel.selectedTask,
      },
      conversationId: agent.conversationId,
      selectedRunId: agent.selectedId,
      tableDocument: workbench.tableDocument,
      focusedJobId: workbench.focusedJobId,
      selectedIds: [...workbench.selectedIds],
      workshop: pinia
        ? {
            selectedTaskId: String(pinia.selectedTaskId ?? ''),
            section: String(pinia.section ?? ''),
            view: String(pinia.view ?? ''),
            overviewSub: String(pinia.overviewSub ?? ''),
            trainingSub: String(pinia.trainingSub ?? ''),
          }
        : null,
      scroll: readScroll(),
      focus: document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null,
    }
  }

  function armWatchdog(ms: number) {
    clearTimeout(watchdog)
    watchdog = setTimeout(() => {
      if (stage.value === 'down') fail('timeout')
    }, ms)
  }

  function begin(next: BackendRestartSignal, capturing = true) {
    if (signal.value?.id === next.id && stage.value !== 'idle') {
      signal.value = next
      return
    }
    signal.value = next
    snapshot = capturing ? capture() : null
    startedAt.value = next.startedAt
    failure.value = null
    failureMessage.value = ''
    stage.value = 'down'
    setRestartQuiet({ offlineUntil: Infinity })
    useWorkbench().connected = false
    armWatchdog(Math.max(0, next.startedAt + DOWN_TIMEOUT - Date.now()))
  }

  function fail(kind: RestartFailure, message = '') {
    clearTimeout(watchdog)
    failure.value = kind
    failureMessage.value = message
    stage.value = 'failed'
    setRestartQuiet({ offlineUntil: 0 })
  }

  function receive(next: BackendRestartSignal) {
    if (next.state === 'down') return begin(next)
    if (signal.value?.id !== next.id || stage.value === 'idle') return
    signal.value = next
    if (next.state === 'failed') fail('backend', next.message)
    else void reconnect()
  }

  async function initialize() {
    if (unsubscribe || !window.yzpt?.app.onRestart) return
    unsubscribe = window.yzpt.app.onRestart(receive)
    // A reload while the backend is down picks the wait up again; nothing older to restore.
    const current = await window.yzpt.app.restart?.()
    if (current?.state === 'down' && stage.value === 'idle') begin(current, false)
  }

  function dispose() {
    unsubscribe?.()
    unsubscribe = undefined
    clearTimeout(watchdog)
  }

  /** App's `backend:changed` handler defers to the restart while it owns the connection. */
  function backendChanged(ready: boolean): boolean {
    if (stage.value === 'idle') return false
    if (!ready) {
      useWorkbench().connected = false
      return true
    }
    if (stage.value === 'down' || stage.value === 'failed') void reconnect()
    return true
  }

  function reconnect(): Promise<void> {
    return (reconnecting ??= (async () => {
      clearTimeout(watchdog)
      const run = ++attempt
      const workbench = useWorkbench()
      const runs = useRuns()
      stage.value = 'reconnecting'
      setRestartQuiet({ offlineUntil: Infinity })
      const revision = runs.recommendationRevision
      for (let index = 0; index < RECONNECT_ATTEMPTS; index++) {
        if (index) await delay(RECONNECT_DELAY)
        if (run !== attempt) return
        await workbench.initialize()
        if (workbench.connected && !workbench.workspaceLoadError) break
      }
      if (run !== attempt) return
      if (!workbench.connected || workbench.workspaceLoadError)
        return fail('reconnect', workbench.workspaceLoadError?.message ?? '')
      stage.value = 'restoring'
      await settle(revision)
      await restore()
      if (run !== attempt) return
      const result = signal.value?.outcome
      if (result === 'rolled_back' || result === 'rejected') stage.value = 'result'
      else finish()
    })().finally(() => {
      reconnecting = undefined
    }))
  }

  /** Wait for the conversation snapshot the reconnected workspace requests. */
  async function settle(revision: number) {
    const workbench = useWorkbench()
    if (!workbench.workspace.path && useWorkbenchMode().mode !== 'agentic') return
    const runs = useRuns()
    const deadline = Date.now() + SETTLE_TIMEOUT
    while (runs.recommendationRevision === revision && Date.now() < deadline) await delay(80)
  }

  async function restore() {
    const saved = snapshot
    const workbench = useWorkbench(),
      mode = useWorkbenchMode(),
      panel = useAgentic(),
      agent = useAgent()
    if (agent.streamError && isRestartNoise(agent.streamError)) agent.streamError = null
    if (!saved || saved.workspacePath !== workbench.workspace.path) return
    if (mode.mode !== saved.mode) mode.change(saved.mode)
    mode.libraryOpen = saved.libraryOpen
    mode.modelopsOpen = saved.modelopsOpen
    mode.narrowTab = saved.narrowTab
    if (saved.conversationId && agent.conversationId !== saved.conversationId &&
        useRuns().runs.some((run) => run.conversation_id === saved.conversationId))
      await agent.openConversation(saved.conversationId)
    if (saved.selectedRunId && agent.selectedId !== saved.selectedRunId &&
        agent.turns.some((run) => run.id === saved.selectedRunId))
      agent.selectedId = saved.selectedRunId
    panel.document = saved.panel.document
    panel.selectedTask = saved.panel.selectedTask
    panel.tab = saved.panel.tab
    panel.panelOpen = saved.panel.panelOpen
    panel.panelMaximized = saved.panel.panelMaximized
    if (saved.tableDocument?.workspace === workbench.workspace.path && !workbench.tableDocument)
      workbench.tableDocument = saved.tableDocument
    if (saved.focusedJobId && !workbench.focusedJobId) workbench.focusedJobId = saved.focusedJobId
    if (saved.selectedIds.length && !workbench.selectedIds.length) {
      const present = new Set(workbench.collection.features.map((feature) => String(feature.id)))
      const selected = saved.selectedIds.filter((id) => present.has(id))
      if (selected.length) workbench.selectedIds = selected
    }
    const workshop = saved.workshop ? await workshopStore().catch(() => undefined) : undefined
    if (workshop && saved.workshop) {
      if (workshop.loaded) await workshop.load().catch(() => undefined)
      const id = saved.workshop.selectedTaskId
      if (id && workshop.selectedTaskId !== id && workshop.tasks.some((task) => task.id === id))
        await workshop.select(id).catch(() => undefined)
      Object.assign(workshop, {
        section: saved.workshop.section,
        view: saved.workshop.view,
        overviewSub: saved.workshop.overviewSub,
        trainingSub: saved.workshop.trainingSub,
      })
    }
    // Views re-render from the refreshed records over a few frames.
    for (let index = 0; index < 3; index++) {
      await nextTick()
      await frame()
      writeScroll(saved.scroll)
    }
  }

  function finish() {
    clearTimeout(watchdog)
    const saved = snapshot
    snapshot = null
    stage.value = 'idle'
    failure.value = null
    setRestartQuiet({ offlineUntil: Date.now() + QUIET_GRACE })
    if (saved) {
      void nextTick().then(async () => {
        await frame()
        writeScroll(saved.scroll)
        if (saved.focus?.isConnected && saved.focus.getClientRects().length)
          saved.focus.focus({ preventScroll: true })
      })
    }
  }

  /** Close the failure or result view and leave the workspace as it is. */
  function dismiss() {
    const failed = stage.value === 'failed'
    attempt++
    finish()
    // The user now sees the workspace as it is, including a disconnected backend.
    if (failed) setRestartQuiet({ offlineUntil: 0 })
  }

  function retry() {
    if (stage.value !== 'failed') return
    failure.value = null
    failureMessage.value = ''
    void reconnect()
  }

  return {
    stage,
    signal,
    outcome,
    failure,
    failureMessage,
    startedAt,
    covering,
    initialize,
    dispose,
    receive,
    backendChanged,
    reconnect,
    retry,
    dismiss,
  }
})
