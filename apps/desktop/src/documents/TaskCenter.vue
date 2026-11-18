<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useWorkbench, type Job, type Collection } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { openEntityPage } from '../app/classicNavigation'
import { jobOutputTarget } from '../app/jobOutput'
import { useAgentic } from '../agentic/workspace'
import { useWorkbenchMode } from '../stores/mode'

const store = useWorkbench()
const tab = ref<'tasks' | 'logs'>('tasks'),
  logs = ref<string[]>([])
const items = computed(() => store.focusedJobId
  ? store.jobs.filter((job) => job.id === store.focusedJobId)
  : [...store.jobs].reverse())
const mode = useWorkbenchMode()
const agentic = useAgentic()
watch(() => store.focusedJobId, (id) => { if (id) tab.value = 'tasks' })
const observationName = (id: unknown) =>
  store.observations.find((item) => item.id === id)?.name || '—'
async function showLogs() {
  tab.value = 'logs'
  logs.value = unwrap(await api().GET('/api/v1/logs')).lines
}
async function cancel(job: Job) {
  unwrap(
    await api().POST('/api/v1/jobs/{identifier}:cancel', {
      params: { path: { identifier: job.id } },
    }),
  )
}
async function review(job: Job) {
  const output = jobOutputTarget(job)
  if (output && !job.result?.pending)
    return void (await openEntityPage(output.type, output.id,
      (page) => mode.mode === 'agentic' ? agentic.showDocument(page) : store.openDocument(page)))
  const target = String(job.params.target_observation_id || job.params.observation_id || '')
  if (target && target !== store.observationId && !(await store.switchObservation(target))) return
  if (target === store.observationId) {
    if (job.result?.pending) store.pending = job.result.pending as Collection
    const id = job.result?.dataset_id || job.result?.dataset_ids?.[0]
    if (id && store.datasets.some((item) => item.id === id)) store.datasetId = id
    if (mode.mode === 'agentic') agentic.showDocument('map')
    else store.openDocument('map')
    await nextTick()
    store.mapAction(job.result?.pending ? 'pendingExtent' : 'extent')
  }
}
const time = (value: string | null | undefined) =>
  value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—'
</script>
<template>
  <div class="document task-center">
    <div class="segmented">
      <button :class="{ active: tab === 'tasks' }" @click="tab = 'tasks'">{{ t('tasks') }}</button>
      <button :class="{ active: tab === 'logs' }" @click="store.perform(showLogs)">
        {{ t('logs') }}
      </button>
      <button v-if="store.focusedJobId" class="button small" @click="store.focusedJobId = ''">
        {{ t('allTasks') }}
      </button>
    </div>
    <pre v-if="tab === 'logs'" class="log-view">{{ logs.join('') }}</pre>
    <div v-else-if="!items.length" class="empty-card">
      <Icon name="task_list_square_ltr" :size="32" /><strong>{{ t('emptyTasks') }}</strong>
    </div>
    <table v-else class="data-table">
      <thead>
        <tr>
          <th>{{ t('name') }}</th>
          <th>{{ t('observation') }}</th>
          <th>{{ t('state') }}</th>
          <th class="progress-col">{{ t('progress') }}</th>
          <th>{{ t('details') }}</th>
          <th>{{ t('createdAt') }}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <tr v-for="job in items" :key="job.id">
          <td>{{ job.title }}</td>
          <td>{{ observationName(job.params.observation_id) }}</td>
          <td>
            <span class="status-tag" :class="job.state">{{ t(job.state as TextKey) }}</span>
          </td>
          <td class="progress-col">
            <div class="progress-bar">
              <i :style="{ width: `${Math.round(job.progress * 100)}%` }" />
            </div>
            <small class="mono">{{ Math.round(job.progress * 100) }}%</small>
          </td>
          <td class="muted">
            {{ job.message }}
            <details v-if="job.result?.items?.length">
              <summary>{{ t('details') }} · {{ job.result.items.length }}</summary>
              <div v-for="(item, index) in job.result.items" :key="index">
                <span class="status-tag" :class="String(item.state)">{{
                  t(item.state as TextKey)
                }}</span>
                {{ item.plot_code || index + 1 }}
                {{ item.message || item.output_path || item.dataset_id }}
              </div>
            </details>
          </td>
          <td class="mono muted">{{ time(job.created_at) }}</td>
          <td class="actions">
            <button
              v-if="['queued', 'running'].includes(job.state)"
              class="button small"
              @click="store.perform(() => cancel(job))"
            >
              {{ t('cancel') }}
            </button>
            <button
              v-if="
                (job.result?.pending || jobOutputTarget(job)) &&
                job.state === 'succeeded'
              "
              class="button small"
              @click="store.perform(() => review(job))"
            >
              {{ t('viewResult') }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
