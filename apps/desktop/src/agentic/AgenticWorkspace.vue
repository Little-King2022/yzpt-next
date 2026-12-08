<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t } from '../app/i18n'
import AgenticSidebar from './AgenticSidebar.vue'
import ConversationPane from './ConversationPane.vue'
import ContextPanel from './ContextPanel.vue'
import { useAgentic } from './workspace'
import '../agent/agent.css'
import './agentic.css'

const ToolLibrary = defineAsyncComponent(() => import('../agent/components/ToolLibrary.vue'))
const ModelOpsPage = defineAsyncComponent(() => import('../modelops/ModelOpsPage.vue'))
const workbench = useWorkbench(),
  mode = useWorkbenchMode(),
  panel = useAgentic()
const contextVisible = computed(() => panel.panelOpen && !mode.libraryOpen &&
  (!mode.modelopsOpen || panel.workshopContext))
const workspace = ref<HTMLElement>()
const workspaceWidth = ref(window.innerWidth)
const sidebarSpace = ref(panel.sidebarCollapsed ? 0 : panel.sidebarWidth)
const sidebarWidth = computed(() => Math.min(380, Math.max(200, panel.sidebarWidth)))
const conversationMinWidth = computed(() => Math.min(480, Math.max(360,
  workspaceWidth.value - sidebarSpace.value - 328)))
// Reserve the conversation and separator space; do not overwrite the viewer's saved preference.
const maxPanelWidth = computed(() => Math.max(320,
  workspaceWidth.value - sidebarSpace.value - conversationMinWidth.value - 8))
const panelWidth = computed(() => Math.min(maxPanelWidth.value, Math.max(320, panel.panelWidth)))
let observer: ResizeObserver | undefined
function measureColumns() {
  if (!workspace.value?.clientWidth) return
  workspaceWidth.value = workspace.value.clientWidth
  sidebarSpace.value = workspace.value.querySelector<HTMLElement>('.agentic-sidebar')?.getBoundingClientRect().width || 0
}
onMounted(() => {
  measureColumns()
  observer = new ResizeObserver(measureColumns)
  if (workspace.value) {
    observer.observe(workspace.value)
    const sidebar = workspace.value.querySelector('.agentic-sidebar')
    if (sidebar) observer.observe(sidebar)
  }
})
watch([contextVisible, () => panel.sidebarCollapsed, sidebarWidth], () => { void nextTick(measureColumns) })
onBeforeUnmount(() => observer?.disconnect())

/** Pointer-driven column resizing with keyboard support on the separators. */
function resize(side: 'sidebar' | 'panel', event: PointerEvent) {
  const start = event.clientX
  const initial = side === 'sidebar' ? sidebarWidth.value : panelWidth.value
  const target = event.currentTarget as HTMLElement
  target.setPointerCapture(event.pointerId)
  const move = (next: PointerEvent) => {
    const delta = next.clientX - start
    if (side === 'sidebar')
      panel.sidebarWidth = Math.round(Math.min(380, Math.max(200, initial + delta)))
    else
      panel.panelWidth = Math.round(
        Math.min(maxPanelWidth.value, Math.max(320, initial - delta)),
      )
  }
  const up = () => {
    target.removeEventListener('pointermove', move)
    target.removeEventListener('pointerup', up)
  }
  target.addEventListener('pointermove', move)
  target.addEventListener('pointerup', up)
}
function nudge(side: 'sidebar' | 'panel', event: KeyboardEvent) {
  const step = event.shiftKey ? 48 : 16
  const sign = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0
  if (!sign) return
  event.preventDefault()
  if (side === 'sidebar')
    panel.sidebarWidth = Math.min(380, Math.max(200, sidebarWidth.value + sign * step))
  else
    panel.panelWidth = Math.min(
      maxPanelWidth.value,
      Math.max(320, panelWidth.value - sign * step),
    )
}
</script>
<template>
  <section
    ref="workspace"
    class="agentic-workspace agent-workbench"
    :class="{
      home: !workbench.workspace.path,
      'panel-closed': !contextVisible,
      'panel-max': contextVisible && panel.panelMaximized,
      'sidebar-closed': panel.sidebarCollapsed,
    }"
    :style="{
      '--sidebar-width': `${sidebarWidth}px`,
      '--panel-width': `${panelWidth}px`,
      '--conversation-min-width': `${conversationMinWidth}px`,
    }"
  >
    <AgenticSidebar v-show="!panel.sidebarCollapsed" />
    <div
      v-show="!panel.sidebarCollapsed"
      class="column-handle"
      role="separator"
      aria-orientation="vertical"
      :aria-label="t('collapseSidebar')"
      :aria-valuemin="200"
      :aria-valuemax="380"
      :aria-valuenow="sidebarWidth"
      tabindex="0"
      @pointerdown="resize('sidebar', $event)"
      @keydown="nudge('sidebar', $event)"
    />
    <main class="agentic-center">
      <ToolLibrary v-if="mode.libraryOpen" />
      <ModelOpsPage v-else-if="mode.modelopsOpen" :context-panel="contextVisible" />
      <ConversationPane v-if="!mode.modelopsOpen" v-show="!mode.libraryOpen" />
    </main>
    <div
      v-show="contextVisible && !panel.panelMaximized"
      class="column-handle"
      role="separator"
      aria-orientation="vertical"
      :aria-label="t('contextPanel')"
      :aria-valuemin="320"
      :aria-valuemax="maxPanelWidth"
      :aria-valuenow="panelWidth"
      tabindex="0"
      @pointerdown="resize('panel', $event)"
      @keydown="nudge('panel', $event)"
    />
    <ContextPanel v-show="contextVisible" />
  </section>
</template>
