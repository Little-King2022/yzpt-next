<script setup lang="ts">
import { isMac, matchesShortcut } from './app/shortcuts'
import {
  computed,
  defineAsyncComponent,
  onMounted,
  onUnmounted,
  ref,
  shallowRef,
  watch,
  type Component,
} from 'vue'
import TitleBar from './shell/TitleBar.vue'
import StatusBar from './shell/StatusBar.vue'
import StartPage from './shell/StartPage.vue'
import ContextMenu from './shell/ContextMenu.vue'
import { useDeveloper } from './stores/developer'
import ConfirmDialog from './ui/ConfirmDialog.vue'
import DemoBar from './demo/DemoBar.vue'
import WorkspaceLoading from './shell/WorkspaceLoading.vue'
import { afterStartupLayout, completeLoading } from './shell/launch'
import { useSettingsDialog } from './stores/settings'
import { useWorkbench } from './stores/workbench'
import { useWorkbenchMode } from './stores/mode'
import { useRepairs } from './stores/repairs'
import { useBackendRestart } from './stores/backendRestart'
import BackendRestart from './shell/BackendRestart.vue'
import type WorkspaceContent from './workbench/WorkspaceContent.vue'
import { useAgent } from './stores/agent'
import { useBot } from './stores/bot'
import { useAgentConnection } from './workbench/agentConnection'
import { t } from './app/i18n'
import { useCommands } from './app/commands'
import {
  applyAppearance,
  chromeColors,
  stepZoom,
  zoomShortcut,
} from './app/appearance'

const Dialogs = defineAsyncComponent(() => import('./dialogs/Dialogs.vue'))
const SettingsDialog = defineAsyncComponent(() => import('./settings/SettingsDialog.vue'))
const DeveloperPanel = defineAsyncComponent(() => import('./developer/DeveloperPanel.vue'))
const store = useWorkbench(),
  repairs = useRepairs(),
  mode = useWorkbenchMode(),
  agent = useAgent(),
  bot = useBot(),
  initializing = ref(true)
const settings = useSettingsDialog(),
  developer = useDeveloper()
const restart = useBackendRestart()
const whenAgentRefreshed = useAgentConnection()
const workspaceContent = shallowRef<Component>()
const workspaceView = ref<InstanceType<typeof WorkspaceContent>>()
const viewsFailed = ref(false)
const wantsWorkspace = computed(() => !!store.workspace.path || mode.mode === 'agentic')
let preparingViews = false
async function prepareViews() {
  if (workspaceContent.value || preparingViews || viewsFailed.value) return
  preparingViews = true
  try {
    // Resolve the selected chat renderer while the backend starts; mounting still waits
    // for workspace readiness. Its Markdown/OpenUI dependencies otherwise load after history.
    if (mode.mode === 'agentic') void import('./agentic/AgentTurn.vue').catch(() => undefined)
    workspaceContent.value = (await import('./workbench/WorkspaceContent.vue')).default
  } catch (error) {
    console.error(error)
    viewsFailed.value = true
  } finally {
    preparingViews = false
  }
}
const loadingPhase = computed(() => {
  if (store.workspaceLoad) return store.workspaceLoad.phase
  if (initializing.value) return 'connect'
  if (wantsWorkspace.value && !workspaceContent.value && !viewsFailed.value) return 'view'
  return null
})
const loadingError = computed(
  () =>
    store.workspaceLoadError?.message ||
    (wantsWorkspace.value && viewsFailed.value ? t('workspaceViewFailed') : ''),
)
const loadingName = computed(
  () =>
    store.workspaceLoad?.name ||
    store.workspaceLoadError?.name ||
    store.workspace.project?.name ||
    '',
)
// A planned backend restart keeps the workspace mounted and visible under its own overlay.
const showLoading = computed(
  () => !restart.covering && (!!loadingPhase.value || !!loadingError.value),
)
const launchReported = ref(false)
const mountedWorkspace = ref(false)
watch([wantsWorkspace, showLoading, workspaceContent], ([wanted, busy, content]) => {
  if (!wanted) mountedWorkspace.value = false
  else if (!busy && content) mountedWorkspace.value = true
})
watch(
  [wantsWorkspace, () => store.workspaceLoad?.phase === 'observation'],
  ([wanted, restoringObservation]) => {
    if (wanted || restoringObservation) void prepareViews()
  },
  { immediate: true },
)
watch(
  () => mode.mode,
  (next) => {
    if (next === 'classic' && store.workspace.path && !showLoading.value)
      void store.perform(store.refreshHierarchy)
  },
  { flush: 'sync' },
)
const commands = useCommands()
let unsubscribe: (() => void) | undefined
let unsubscribeBot: (() => void) | undefined
function onVisibilityChange() {
  if (!document.hidden && mode.mode === 'agentic' && agent.isBotConversation)
    void bot.markAllRead().catch(() => undefined)
}
/** App-wide shortcuts that work in both modes, with or without a project. */
function globalKeys(event: KeyboardEvent) {
  if (matchesShortcut(event, 'Ctrl+,')) {
    event.preventDefault()
    settings.toggle()
  } else if (developer.enabled && matchesShortcut(event, 'Ctrl+Shift+D')) {
    event.preventDefault()
    developer.toggle()
  }
}
/** Ctrl/CMD +/-/0 zooms the window from anywhere, including text fields and dialogs. */
function zoomKeys(event: KeyboardEvent) {
  const direction = zoomShortcut(event, isMac)
  if (direction === undefined) return
  event.preventDefault()
  event.stopPropagation()
  const current = store.appearance.zoom
  const zoom = stepZoom(current, direction)
  if (zoom !== current) void store.perform(() => store.setAppearance({ zoom }))
}
let startupDetails: Promise<unknown> | undefined
let appearanceApplied: Promise<void> | undefined
watch(
  [() => store.theme, () => store.appearance],
  ([theme, appearance]) => {
    document.documentElement.dataset.theme = theme
    document.documentElement.classList.toggle('dark', theme === 'dark')
    appearanceApplied = applyAppearance(appearance).then(async () => {
      await window.yzpt?.app.chrome?.(chromeColors())
    })
    return appearanceApplied
  },
  { immediate: true, deep: true },
)
watch(
  [loadingPhase, loadingName, loadingError, () => store.appearance.motion, () => mode.mode],
  async ([phase, name, error, motion], _, onCleanup) => {
    if (launchReported.value) return
    const report = window.yzpt?.app.reportLaunch
    if (error) {
      launchReported.value = true
      report?.('retryable-error')
      return
    }
    report?.({ phase: phase ?? 'view', name, motion })
    if (phase) return

    const controller = new AbortController()
    onCleanup(() => controller.abort())
    await Promise.allSettled([startupDetails, appearanceApplied])
    await document.fonts.ready
    if (controller.signal.aborted) return
    // The native window is hidden, but its content has its final size and can render.
    try {
      if (mode.mode === 'agentic') await whenAgentRefreshed()
      await workspaceView.value?.prepareStartup(controller.signal)
    } catch (error) {
      if (controller.signal.aborted) return
      console.error(error)
      viewsFailed.value = true
      return
    }
    await afterStartupLayout(controller.signal)
    if (controller.signal.aborted) return
    launchReported.value = true
    report?.('ready')
  },
  { immediate: true, flush: 'post' },
)
async function retryLoad() {
  if (viewsFailed.value && !store.workspaceLoadError) window.location.reload()
  else await store.initialize()
}
onMounted(async () => {
  window.addEventListener('keydown', zoomKeys, true)
  window.addEventListener('keydown', commands.keydown, true)
  window.addEventListener('keydown', globalKeys)
  document.addEventListener('visibilitychange', onVisibilityChange)
  unsubscribe = window.yzpt?.app.onBackendChange((ready) => {
    if (restart.backendChanged(ready)) return
    if (ready) void store.initialize()
    else store.connected = false
  })
  void repairs.initialize().catch(() => undefined)
  void restart.initialize().catch(() => undefined)
  startupDetails = (await store.initialize())?.details
  mode.initialize(store.layout)
  initializing.value = false
  unsubscribeBot = window.yzpt?.app.onOpenBot?.(() => {
    void store.perform(bot.showConversation)
  })
})
onUnmounted(() => {
  window.removeEventListener('keydown', zoomKeys, true)
  window.removeEventListener('keydown', commands.keydown, true)
  window.removeEventListener('keydown', globalKeys)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  store.dispose()
  mode.dispose()
  repairs.dispose()
  restart.dispose()
  unsubscribe?.()
  unsubscribeBot?.()
})
</script>
<template>
  <el-config-provider
    size="small"
    :message="{ max: 3, grouping: true, placement: 'bottom', offset: 44 }"
  >
    <main class="app-shell">
      <TitleBar />
      <DemoBar />
      <Transition name="loading-out" :css="launchReported" @before-leave="completeLoading">
        <WorkspaceLoading
          v-if="showLoading"
          :phase="loadingPhase"
          :name="loadingName"
          :mode="mode.mode"
          :error="loadingError"
          @retry="retryLoad"
        />
      </Transition>
      <component
        :is="workspaceContent"
        v-if="mountedWorkspace && workspaceContent"
        v-show="!showLoading"
        ref="workspaceView"
      />
      <StartPage v-else-if="!showLoading" />
      <StatusBar v-show="!showLoading" />
      <BackendRestart />
      <Dialogs v-if="store.dialog || !initializing" />
      <ContextMenu />
      <SettingsDialog v-if="settings.open" />
      <DeveloperPanel v-if="developer.enabled" />
      <ConfirmDialog />
    </main>
  </el-config-provider>
</template>
