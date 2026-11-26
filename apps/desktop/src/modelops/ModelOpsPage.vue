<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Icon from '../app/Icon.vue'
import ConversationPane from '../agentic/ConversationPane.vue'
import { useAgent } from '../stores/agent'
import { useModelops } from '../stores/modelops'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import WorkshopBody from './WorkshopBody.vue'
import NewTaskDialog from './dialogs/NewTaskDialog.vue'
import { mt } from './zh-CN'

/** Agentic model workshop: the CV Agent owns the centre; structured tools live in a right dock. */
const store = useModelops(),
  agent = useAgent(),
  runState = useRuns(),
  workbench = useWorkbench()
const DOCK = 'yzpt.modelops.workspace-dock.v2'
function saved() {
  try {
    return JSON.parse(localStorage.getItem(DOCK) || '{}') as { open?: boolean; width?: number }
  } catch {
    return {}
  }
}
const dockOpen = ref(saved().open !== false),
  dockWidth = ref(saved().width ?? 560),
  creating = ref(false)
let agentRefreshTimer: ReturnType<typeof setTimeout> | undefined
watch([dockOpen, dockWidth], () => {
  try {
    localStorage.setItem(DOCK, JSON.stringify({ open: dockOpen.value, width: dockWidth.value }))
  } catch {
    // Layout preference only.
  }
})
async function enter() {
  const task = store.selectedTask
  if (task) await agent.enterWorkshop(task.id, task.conversation_ids)
}
onMounted(() => {
  void workbench.perform(async () => {
    await store.attach()
    await runState.syncModelops().catch(() => undefined)
    await enter()
  })
})
watch(
  () => store.selectedTaskId,
  (id, previous) => {
    if (id && previous !== undefined && id !== previous) void workbench.perform(enter)
  },
)
// A new CV conversation joins its task; refresh the task to list it.
watch(
  () => agent.conversationId,
  (id) => {
    if (id && store.selectedTask && !store.selectedTask.conversation_ids.includes(id))
      void store.refreshDetail().catch(() => undefined)
  },
)
function scheduleAgentRefresh() {
  clearTimeout(agentRefreshTimer)
  if (!agent.active) return
  agentRefreshTimer = setTimeout(async () => {
    await store.refreshDetail().catch(() => undefined)
    scheduleAgentRefresh()
  }, 1200)
}
// CV Agent tools can create snapshots and splits synchronously without producing a Job event.
// Keep derived task counts fresh during the run and reconcile once more at its terminal state.
watch(
  () => agent.active,
  (active, previous) => {
    if (active) scheduleAgentRefresh()
    else {
      clearTimeout(agentRefreshTimer)
      if (previous) void store.refreshState().catch(() => undefined)
    }
  },
)
onBeforeUnmount(() => {
  clearTimeout(agentRefreshTimer)
  store.detach()
  void agent.leaveWorkshop()
})
function resize(event: PointerEvent) {
  const start = event.clientX,
    initial = dockWidth.value
  const target = event.currentTarget as HTMLElement
  target.setPointerCapture(event.pointerId)
  const move = (next: PointerEvent) => {
    dockWidth.value = Math.round(
      Math.min(window.innerWidth * 0.65, Math.max(420, initial - (next.clientX - start))),
    )
  }
  const up = () => {
    target.removeEventListener('pointermove', move)
    target.removeEventListener('pointerup', up)
  }
  target.addEventListener('pointermove', move)
  target.addEventListener('pointerup', up)
}
</script>

<template>
  <section
    class="modelops-page"
    :style="{ '--dock-width': `${dockWidth}px` }"
    :class="{ 'dock-closed': !dockOpen }"
  >
    <main class="cv-agent-main" :aria-label="mt('cvAgent')">
      <ConversationPane />
      <button
        v-if="!dockOpen"
        type="button"
        class="button small workspace-toggle"
        @click="dockOpen = true"
      >
        <Icon name="panel_right" :size="15" />{{ mt('showWorkspace') }}
      </button>
    </main>
    <div
      v-show="dockOpen"
      class="column-handle"
      role="separator"
      aria-orientation="vertical"
      :aria-label="mt('workspace')"
      @pointerdown="resize"
    />
    <aside v-show="dockOpen" class="workspace-dock" :aria-label="mt('workspace')">
      <WorkshopBody @create="creating = true">
        <template #actions>
          <button
            type="button"
            class="agent-icon-button"
            :aria-label="mt('hideWorkspace')"
            :title="mt('hideWorkspace')"
            @click="dockOpen = false"
          >
            <Icon name="panel_right_contract" :size="16" />
          </button>
        </template>
      </WorkshopBody>
    </aside>
    <NewTaskDialog v-model="creating" @created="(task) => store.select(task.id)" />
  </section>
</template>

<style scoped>
.modelops-page {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto var(--dock-width);
  flex: 1;
  min-height: 0;
}
.modelops-page.dock-closed {
  grid-template-columns: minmax(0, 1fr);
}
.cv-agent-main,
.workspace-dock {
  display: grid;
  min-width: 0;
  min-height: 0;
  background: var(--yz-bg);
}
.cv-agent-main {
  position: relative;
  overflow: hidden;
}
.workspace-dock {
  position: relative;
  z-index: 1;
  border-left: 1px solid var(--yz-border);
}
.cv-agent-main :deep(.conversation-pane) {
  min-height: 0;
}
.workspace-toggle {
  position: absolute;
  z-index: 2;
  top: 9px;
  right: 12px;
  box-shadow: var(--yz-shadow-sm);
}
</style>
