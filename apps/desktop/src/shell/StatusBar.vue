<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useWorkbench, type Job } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t, format, type TextKey } from '../app/i18n'
import { crsDisplayName } from '../app/crs'
import Icon from '../app/Icon.vue'
import SystemMonitor from './SystemMonitor.vue'
import { useAgentic } from '../agentic/workspace'
import { useWorkbenchMode } from '../stores/mode'
import { useRepairs, type RepairStep } from '../stores/repairs'
import { useBackendRestart } from '../stores/backendRestart'
import { mapStatusVisible } from './mapStatus'

const REPAIR_PHASE_LABELS: Record<RepairStep, TextKey> = {
  waiting: 'repairStepWaiting',
  applying: 'repairStepApplying',
  verifying: 'repairStepVerifying',
  restarting: 'repairStepRestarting',
}
const repairs = useRepairs(),
  restart = useBackendRestart()
const mode = useWorkbenchMode()
const store = useWorkbench(),
  open = ref(false),
  root = ref<HTMLElement>()
const panel = useAgentic()
const showMapStatus = computed(() => mapStatusVisible({
  workspaceOpen: !!store.workspace.path,
  workspaceVisible: !store.workspaceLoad && !store.workspaceLoadError && !restart.covering,
  mode: mode.mode,
  mapDocumentVisible: store.mapDocumentVisible,
  libraryOpen: mode.libraryOpen,
  modelopsOpen: mode.modelopsOpen,
  panelOpen: panel.panelOpen,
  panelTab: panel.tab,
  panelDocument: panel.document,
}))
const recentJobs = computed(() => [...store.jobs].reverse().slice(0, 8))
const crsName = computed(() => crsDisplayName(store.collection.crs))
const progress = computed(() => {
  const items = store.running
  return items.length ? items.reduce((sum, job) => sum + job.progress, 0) / items.length : 0
})
async function cancel(job: Job) {
  unwrap(
    await api().POST('/api/v1/jobs/{identifier}:cancel', {
      params: { path: { identifier: job.id } },
    }),
  )
}
function outside(event: PointerEvent) {
  if (!root.value?.contains(event.target as Node)) open.value = false
}
onMounted(() => window.addEventListener('pointerdown', outside))
onUnmounted(() => window.removeEventListener('pointerdown', outside))
</script>
<template>
  <footer class="statusbar">
    <span v-if="repairs.active || restart.covering" class="status-item status-repair" role="status">
      <span class="spinner small" />{{ t('repairProgress') }} ·
      {{
        repairs.active
          ? t(REPAIR_PHASE_LABELS[repairs.active.phase as RepairStep])
          : t('restartStepRestore')
      }}
    </span>
    <span v-else class="status-item">
      <span class="status-dot" :class="{ online: store.connected }" />{{
        store.connected ? t('ready') : t('offline')
      }}
    </span>
    <template v-if="store.observationId && showMapStatus">
      <span v-if="store.selectedIds.length" class="status-item">{{
        format('countSelected', store.selectedIds.length)
      }}</span>
      <span class="status-item status-coordinate mono">{{ store.coordinate }}</span>
      <span class="status-item status-scale mono">{{ store.scale }}</span>
      <span class="status-item status-crs mono" :title="store.collection.crs">{{ crsName }}</span>
    </template>
    <div class="status-spacer" />
    <SystemMonitor />
    <div ref="root" class="status-tasks">
      <button
        v-if="store.workspace.path"
        class="status-item status-button"
        :class="{ busy: store.running.length }"
        :aria-label="t('tasks')"
        @click="open = !open"
      >
        <span v-if="store.running.length" class="spinner small" />
        <Icon v-else name="task_list_square_ltr" :size="13" />
        <span v-if="store.running.length">{{ store.running[0].title }}</span>
        <span v-else>{{ t('tasks') }}</span>
        <span v-if="store.running.length" class="status-progress"
          ><i :style="{ width: `${Math.round(progress * 100)}%` }"
        /></span>
        <b v-if="store.running.length > 1">{{ store.running.length }}</b>
      </button>
      <div v-if="open" class="task-popover">
        <header>
          <strong>{{ t('tasks') }}</strong>
          <button
            class="link-button"
            @click="
              () => {
                open = false
                store.openDocument('tasks')
              }
            "
          >
            {{ t('allTasks') }}
          </button>
        </header>
        <div v-if="!recentJobs.length" class="inline-empty">
          <Icon name="task_list_square_ltr" :size="20" />{{ t('emptyTasks') }}
        </div>
        <div v-for="job in recentJobs" :key="job.id" class="task-row">
          <div class="task-row-head">
            <span class="task-title">{{ job.title }}</span>
            <span class="status-tag" :class="job.state">{{ t(job.state as TextKey) }}</span>
          </div>
          <div class="task-row-body">
            <span class="task-message">{{ job.message }}</span>
            <button
              v-if="['queued', 'running'].includes(job.state)"
              class="link-button"
              @click="store.perform(() => cancel(job))"
            >
              {{ t('cancel') }}
            </button>
          </div>
          <div v-if="['queued', 'running'].includes(job.state)" class="progress-bar">
            <i :style="{ width: `${Math.round(job.progress * 100)}%` }" />
          </div>
        </div>
      </div>
    </div>
  </footer>
</template>
