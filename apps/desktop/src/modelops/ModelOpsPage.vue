<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Icon from '../app/Icon.vue'
import ConversationPane from '../agentic/ConversationPane.vue'
import { useAgent } from '../stores/agent'
import { useModelops } from '../stores/modelops'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { useAgentic } from '../agentic/workspace'
import WorkshopBody from './WorkshopBody.vue'
import NewTaskDialog from './dialogs/NewTaskDialog.vue'
import { mt } from './zh-CN'

/** Agentic model workshop: the CV Agent owns the centre; structured tools live in a right dock. */
const store = useModelops(),
  agent = useAgent(),
  runState = useRuns(),
  workbench = useWorkbench(),
  panel = useAgentic()
const props = defineProps<{ contextPanel?: boolean }>()
const DOCK_WIDTH = 'yzpt.modelops.dock-width.v1'
function savedWidth() {
  try {
    const raw = Number(localStorage.getItem(DOCK_WIDTH))
    if (Number.isFinite(raw) && raw > 0) return raw
    const legacy = JSON.parse(localStorage.getItem('yzpt.modelops.workspace-dock.v2') || '{}') as {
      width?: number
    }
    if (typeof legacy.width === 'number' && Number.isFinite(legacy.width)) return legacy.width
  } catch {
    // Layout preference only.
  }
  return 620
}
const dockWidth = ref(savedWidth())
const creating = ref(false)
const ready = ref(false)
const page = ref<HTMLElement>()
const pageWidth = ref(0)
const maxWidth = computed(() =>
  Math.max(360, Math.floor(pageWidth.value - 425)),
)
const minWidth = computed(() => Math.min(360, maxWidth.value))
const visibleWidth = computed(() => clampWidth(dockWidth.value))
const compactSplit = computed(() => pageWidth.value > 0 && pageWidth.value < 785)
const showAgent = computed(() => props.contextPanel || store.layout !== 'workspace')
const showDock = computed(() => !props.contextPanel &&
  (store.layout === 'workspace' || (store.layout === 'split' && !compactSplit.value)))
function toggleWorkspace() {
  if (props.contextPanel) panel.togglePanel()
  else store.layout = showDock.value ? 'agent' : compactSplit.value ? 'workspace' : 'split'
}
const conversationAvailable = computed(
  () => ready.value && !!store.selectedTaskId && agent.workshopTaskId === store.selectedTaskId,
)
let observer: ResizeObserver | undefined
let mounted = false
let drag: { id: number; x: number; width: number; handle: HTMLElement } | undefined
let resizeFrame = 0
let agentRefreshTimer: ReturnType<typeof setTimeout> | undefined
watch(dockWidth, (width) => {
  try {
    localStorage.setItem(DOCK_WIDTH, String(width))
  } catch {
    // Layout preference only.
  }
})
async function enter() {
  const task = store.selectedTask
  if (task) await agent.enterWorkshop(task.id, task.conversation_ids)
  else await agent.leaveWorkshop()
}
onMounted(() => {
  mounted = true
  if (page.value) {
    pageWidth.value = page.value.clientWidth
    observer = new ResizeObserver(([entry]) => {
      pageWidth.value = entry.contentRect.width
    })
    observer.observe(page.value)
  }
  void workbench.perform(async () => {
    await store.attach()
    await runState.syncModelops().catch(() => undefined)
    if (mounted) ready.value = true
  })
})
watch([ready, () => store.selectedTaskId], ([loaded]) => {
  if (loaded) void workbench.perform(enter)
})
watch([() => store.section, () => store.selectedTaskId, () => store.layout], () => {
  panel.workshopContext = false
})
// A new CV conversation joins its task; refresh the task to list it.
watch(
  () => agent.conversationId,
  (id) => {
    if (
      conversationAvailable.value &&
      id &&
      store.selectedTask &&
      !store.selectedTask.conversation_ids.includes(id)
    )
      void store.refreshDetail().catch(() => undefined)
  },
)
function scheduleAgentRefresh() {
  clearTimeout(agentRefreshTimer)
  if (!mounted || !conversationAvailable.value || !agent.active) return
  agentRefreshTimer = setTimeout(async () => {
    const training = store.activeJobs.some((job) =>
      job.params?.op === 'train' && job.params.task_id === store.selectedTaskId)
    if (!training) await store.refreshDetail().catch(() => undefined)
    scheduleAgentRefresh()
  }, 1200)
}
// Keep a fallback for synchronous Agent tools and reconcile once more at the run's terminal state.
watch(
  () => conversationAvailable.value && agent.active,
  (active, previous) => {
    if (active) scheduleAgentRefresh()
    else {
      clearTimeout(agentRefreshTimer)
      if (previous) void store.refreshState().catch(() => undefined)
    }
  },
)
onBeforeUnmount(() => {
  mounted = false
  clearResize()
  observer?.disconnect()
  clearTimeout(agentRefreshTimer)
  store.detach()
  void agent.leaveWorkshop()
})
function clampWidth(width: number) {
  return Math.round(Math.min(maxWidth.value, Math.max(minWidth.value, width)))
}
function startResize(event: PointerEvent) {
  if (event.button !== 0 || !event.isPrimary || drag) return
  const target = event.currentTarget as HTMLElement
  target.setPointerCapture(event.pointerId)
  drag = { id: event.pointerId, x: event.clientX, width: visibleWidth.value, handle: target }
  target.classList.add('is-resizing')
}
function moveResize(event: PointerEvent) {
  const current = drag
  if (current?.id !== event.pointerId) return
  const offset = current.width - clampWidth(current.width + current.x - event.clientX)
  cancelAnimationFrame(resizeFrame)
  resizeFrame = requestAnimationFrame(() => {
    current.handle.style.setProperty('--resize-offset', `${offset}px`)
  })
}
function commitResize(event: PointerEvent) {
  if (drag?.id !== event.pointerId) return
  const width = clampWidth(drag.width + drag.x - event.clientX)
  if (width !== visibleWidth.value) dockWidth.value = width
  clearResize()
}
function cancelResize(event: PointerEvent) {
  if (drag?.id === event.pointerId) clearResize()
}
function clearResize() {
  cancelAnimationFrame(resizeFrame)
  drag?.handle.classList.remove('is-resizing')
  drag?.handle.style.removeProperty('--resize-offset')
  drag = undefined
}
function nudge(event: KeyboardEvent) {
  if (drag) return
  const direction = event.key === 'ArrowLeft' ? 1 : event.key === 'ArrowRight' ? -1 : 0
  if (!direction) return
  event.preventDefault()
  dockWidth.value = clampWidth(visibleWidth.value + direction * (event.shiftKey ? 48 : 16))
}
</script>

<template>
  <section
    ref="page"
    class="modelops-page"
    :style="{ '--dock-width': `${visibleWidth}px` }"
    :class="{
      'dock-closed': !showDock,
      'agent-closed': !showAgent,
    }"
  >
    <div v-show="showAgent" class="cv-agent-main" :aria-label="mt('cvAgent')">
      <ConversationPane workshop :available="conversationAvailable">
        <template #panel-toggle>
          <button
            type="button"
            class="agent-icon-button workspace-toggle"
            :aria-label="mt(showDock ? 'hideWorkspace' : 'showWorkspace')"
            :title="mt(showDock ? 'hideWorkspace' : 'showWorkspace')"
            :aria-expanded="showDock"
            aria-controls="modelops-workspace"
            @click="toggleWorkspace"
          >
            <Icon :name="showDock ? 'panel_right_contract' : 'panel_right'" :size="17" />
          </button>
        </template>
      </ConversationPane>
    </div>
    <div
      v-show="showAgent && showDock"
      class="column-handle"
      role="separator"
      aria-orientation="vertical"
      :aria-label="mt('workspace')"
      aria-controls="modelops-workspace"
      :aria-valuemin="minWidth"
      :aria-valuemax="maxWidth"
      :aria-valuenow="visibleWidth"
      tabindex="0"
      @pointerdown="startResize"
      @pointermove="moveResize"
      @pointerup="commitResize"
      @pointercancel="cancelResize"
      @lostpointercapture="cancelResize"
      @keydown="nudge"
    />
    <aside
      id="modelops-workspace"
      v-show="showDock"
      class="workspace-dock"
      :aria-label="mt('workspace')"
    >
      <WorkshopBody agentic @create="creating = true" />
    </aside>
    <NewTaskDialog v-model="creating" />
  </section>
</template>

<style scoped>
.modelops-page {
  position: relative;
  display: grid;
  grid-template-columns: minmax(420px, 1fr) auto var(--dock-width);
  grid-template-rows: minmax(0, 1fr);
  flex: 1;
  min-width: 0;
  min-height: 0;
}
.modelops-page.dock-closed,
.modelops-page.agent-closed {
  grid-template-columns: minmax(0, 1fr);
}
.modelops-page.agent-closed .workspace-dock {
  border-left: 0;
}
.cv-agent-main,
.workspace-dock {
  display: grid;
  grid-template: minmax(0, 1fr) / minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  background: var(--yz-bg);
}
.modelops-page > .column-handle {
  touch-action: none;
}
.column-handle.is-resizing::after {
  background: var(--yz-accent);
  transform: translateX(var(--resize-offset, 0px));
  will-change: transform;
  transition: none;
}
.cv-agent-main {
  overflow: hidden;
  container-type: inline-size;
}
.workspace-dock {
  position: relative;
  z-index: 1;
  border-left: 1px solid var(--yz-border);
}
.workspace-toggle[aria-expanded='true'] {
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
}
@container (max-width: 480px) {
  .cv-agent-main :deep(.pane-header) {
    padding-inline: 12px;
    gap: 3px;
  }
  .cv-agent-main :deep(.pane-header .status-tag) {
    flex: none;
    white-space: nowrap;
  }
  .cv-agent-main :deep(.messages) {
    padding-inline: 14px;
  }
  .cv-agent-main :deep(.turn-actions) {
    flex-wrap: wrap;
  }
}
</style>
