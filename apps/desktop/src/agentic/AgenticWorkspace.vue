<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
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

/** Pointer-driven column resizing with keyboard support on the separators. */
function resize(side: 'sidebar' | 'panel', event: PointerEvent) {
  const start = event.clientX
  const initial = side === 'sidebar' ? panel.sidebarWidth : panel.panelWidth
  const target = event.currentTarget as HTMLElement
  target.setPointerCapture(event.pointerId)
  const move = (next: PointerEvent) => {
    const delta = next.clientX - start
    if (side === 'sidebar')
      panel.sidebarWidth = Math.round(Math.min(380, Math.max(200, initial + delta)))
    else
      panel.panelWidth = Math.round(
        Math.min(window.innerWidth * 0.62, Math.max(320, initial - delta)),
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
    panel.sidebarWidth = Math.min(380, Math.max(200, panel.sidebarWidth + sign * step))
  else
    panel.panelWidth = Math.min(
      window.innerWidth * 0.62,
      Math.max(320, panel.panelWidth - sign * step),
    )
}
</script>
<template>
  <section
    class="agentic-workspace agent-workbench"
    :class="{
      home: !workbench.workspace.path,
      'panel-closed': !panel.panelOpen || mode.modelopsOpen,
      'panel-max': panel.panelOpen && panel.panelMaximized && !mode.modelopsOpen,
      'sidebar-closed': panel.sidebarCollapsed,
    }"
    :style="{
      '--sidebar-width': `${panel.sidebarWidth}px`,
      '--panel-width': `${panel.panelWidth}px`,
    }"
  >
    <AgenticSidebar v-show="!panel.sidebarCollapsed" />
    <div
      v-show="!panel.sidebarCollapsed"
      class="column-handle"
      role="separator"
      aria-orientation="vertical"
      :aria-label="t('collapseSidebar')"
      :aria-valuenow="panel.sidebarWidth"
      tabindex="0"
      @pointerdown="resize('sidebar', $event)"
      @keydown="nudge('sidebar', $event)"
    />
    <main class="agentic-center">
      <ToolLibrary v-if="mode.libraryOpen" />
      <ModelOpsPage v-else-if="mode.modelopsOpen" />
      <ConversationPane v-if="!mode.modelopsOpen" v-show="!mode.libraryOpen" />
    </main>
    <div
      v-show="panel.panelOpen && !panel.panelMaximized && !mode.libraryOpen && !mode.modelopsOpen"
      class="column-handle"
      role="separator"
      aria-orientation="vertical"
      :aria-label="t('contextPanel')"
      :aria-valuenow="panel.panelWidth"
      tabindex="0"
      @pointerdown="resize('panel', $event)"
      @keydown="nudge('panel', $event)"
    />
    <ContextPanel v-show="panel.panelOpen && !mode.libraryOpen && !mode.modelopsOpen" />
  </section>
</template>
