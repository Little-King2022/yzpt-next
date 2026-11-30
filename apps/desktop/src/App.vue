<script setup lang="ts">
import { isMac, matchesShortcut } from './app/shortcuts'
import { onMounted, onUnmounted, ref, watch } from 'vue'
import TitleBar from './shell/TitleBar.vue'
import StatusBar from './shell/StatusBar.vue'
import StartPage from './shell/StartPage.vue'
import Ribbon from './ribbon/Ribbon.vue'
import Dialogs from './dialogs/Dialogs.vue'
import ContextMenu from './shell/ContextMenu.vue'
import SettingsDialog from './settings/SettingsDialog.vue'
import DeveloperPanel from './developer/DeveloperPanel.vue'
import { useDeveloper } from './stores/developer'
import ConfirmDialog from './ui/ConfirmDialog.vue'
import DemoBar from './demo/DemoBar.vue'
import { useSettingsDialog } from './stores/settings'
import ClassicWorkbench from './workbench/ClassicWorkbench.vue'
import AgenticWorkspace from './agentic/AgenticWorkspace.vue'
import { useWorkbench } from './stores/workbench'
import { useWorkbenchMode } from './stores/mode'
import { useAgent } from './stores/agent'
import { useBot } from './stores/bot'
import { t } from './app/i18n'
import { useCommands } from './app/commands'
import {
  applyAppearance,
  cachedAppearance,
  chromeColors,
  normalizeAppearance,
  stepZoom,
  zoomShortcut,
} from './app/appearance'
const store = useWorkbench(),
  mode = useWorkbenchMode(),
  agent = useAgent(),
  bot = useBot(),
  initializing = ref(true)
const settings = useSettingsDialog(),
  developer = useDeveloper()
watch(
  () => mode.mode,
  (next) => {
    if (next === 'classic' && store.workspace.path) void store.perform(store.refreshHierarchy)
  },
)
const commands = useCommands()
let unsubscribe: (() => void) | undefined
let unsubscribeBot: (() => void) | undefined
function onVisibilityChange() {
  if (!document.hidden && agent.isBotConversation) void bot.markAllRead().catch(() => undefined)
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
  const current = normalizeAppearance(store.preferences.appearance ?? cachedAppearance()).zoom
  const zoom = stepZoom(current, direction)
  if (zoom !== current) void store.perform(() => store.setAppearance({ zoom }))
}
watch(
  () =>
    [store.theme, normalizeAppearance(store.preferences.appearance ?? cachedAppearance())] as const,
  async ([theme, appearance]) => {
    document.documentElement.dataset.theme = theme
    document.documentElement.classList.toggle('dark', theme === 'dark')
    await applyAppearance(appearance)
    await window.yzpt?.app.chrome?.(chromeColors())
  },
  { immediate: true, deep: true },
)
onMounted(async () => {
  window.addEventListener('keydown', zoomKeys, true)
  window.addEventListener('keydown', commands.keydown, true)
  window.addEventListener('keydown', globalKeys)
  document.addEventListener('visibilitychange', onVisibilityChange)
  await store.perform(store.initialize)
  mode.initialize(store.layout)
  initializing.value = false
  unsubscribe = window.yzpt?.app.onBackendChange((ready) => {
    store.connected = ready
    if (ready) void store.perform(store.initialize)
  })
  unsubscribeBot = window.yzpt?.app.onOpenBot?.(() => {
    mode.change('agentic')
    mode.libraryOpen = false
    mode.modelopsOpen = false
    void store.perform(() => agent.openBot())
  })
})
onUnmounted(() => {
  window.removeEventListener('keydown', zoomKeys, true)
  window.removeEventListener('keydown', commands.keydown, true)
  window.removeEventListener('keydown', globalKeys)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  store.dispose()
  mode.dispose()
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
      <div v-if="initializing" class="startup"><span class="spinner" /></div>
      <!-- Agentic works with or without an open project; Classic needs one. -->
      <template v-else-if="store.workspace.path || mode.mode === 'agentic'">
        <Ribbon v-if="store.workspace.path" v-show="mode.mode === 'classic'" />
        <div class="shared-workbench" :class="{ 'agentic-mode': mode.mode === 'agentic' }">
          <AgenticWorkspace v-show="mode.mode === 'agentic'" />
          <!-- One map/workbench instance: docked in the Agentic map panel, full width in Classic. -->
          <Teleport
            v-if="store.workspace.path"
            defer
            to="#agentic-map-slot"
            :disabled="mode.mode !== 'agentic'"
          >
            <ClassicWorkbench class="shared-evidence" :compact="mode.mode === 'agentic'" />
          </Teleport>
        </div>
      </template>
      <StartPage v-else />
      <StatusBar />
      <Dialogs />
      <ContextMenu />
      <SettingsDialog />
      <DeveloperPanel v-if="developer.enabled" />
      <ConfirmDialog />
    </main>
  </el-config-provider>
</template>
<style scoped>
.shared-workbench {
  display: flex;
  flex: 1;
  min-height: 0;
  min-width: 0;
}
.shared-evidence {
  flex: 1;
  min-width: 0;
}
</style>
