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
import YSelect from '../ui/YSelect.vue'
import { filterTaskJobs } from './taskCenter'

const store = useWorkbench()
const tab = ref<'tasks' | 'logs'>('tasks'),
  logs = ref<string[]>([])
const query = ref('')
const stateFilter = ref('')
const list = ref<HTMLElement>()
const allItems = computed(() =>
  store.focusedJobId
    ? store.jobs.filter((job) => job.id === store.focusedJobId)
    : [...store.jobs].reverse(),
)
const observationNames = computed(
  () => new Map(store.observations.map((item) => [item.id, item.name])),
)
const items = computed(() =>
  store.focusedJobId
    ? allItems.value
    : filterTaskJobs(allItems.value, query.value, stateFilter.value, observationNames.value),
)
const hasFilters = computed(() => !!query.value.trim() || !!stateFilter.value)
const stateOptions = computed(() => [
  { value: '', label: t('allTaskStates') },
  ...['queued', 'running', 'succeeded', 'failed', 'cancelled'].map((state) => ({
    value: state,
    label: t(state as TextKey),
  })),
])
const mode = useWorkbenchMode()
const agentic = useAgentic()
function clearFilters() {
  query.value = ''
  stateFilter.value = ''
}
watch(
  () => store.focusedJobId,
  (id) => {
    clearFilters()
    if (id) tab.value = 'tasks'
  },
)
watch([query, stateFilter], () => {
  if (list.value) list.value.scrollTop = 0
})
const observationName = (id: unknown) => observationNames.value.get(String(id || '')) || ''
const progress = (job: Job) => Math.min(100, Math.max(0, Math.round(job.progress * 100)))
const isActive = (job: Job) => ['queued', 'running'].includes(job.state)
const hasDetails = (job: Job) =>
  job.message.length > 80 ||
  job.error_detail ||
  job.error_code ||
  job.result?.items?.length ||
  job.result?.output_path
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
    return void (await openEntityPage(output.type, output.id, (page) =>
      mode.mode === 'agentic' ? agentic.showDocument(page) : store.openDocument(page),
    ))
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
    <div class="segmented task-center-tabs">
      <button :class="{ active: tab === 'tasks' }" @click="tab = 'tasks'">{{ t('tasks') }}</button>
      <button :class="{ active: tab === 'logs' }" @click="store.perform(showLogs)">
        {{ t('logs') }}
      </button>
      <button v-if="store.focusedJobId" class="button small" @click="store.focusedJobId = ''">
        {{ t('allTasks') }}
      </button>
    </div>
    <pre v-if="tab === 'logs'" class="log-view">{{ logs.join('') }}</pre>
    <template v-else>
      <div v-if="!store.focusedJobId" class="task-toolbar">
        <label class="task-search">
          <Icon name="search" :size="16" />
          <input
            v-model="query"
            type="search"
            :aria-label="t('taskSearch')"
            :placeholder="t('name')"
          />
        </label>
        <YSelect
          v-model="stateFilter"
          :options="stateOptions"
          :aria-label="t('state')"
          class="task-state-filter"
        />
        <span class="task-count mono" role="status"
          >{{ items.length }} / {{ allItems.length }}</span
        >
        <button v-if="hasFilters" class="button small" @click="clearFilters">
          {{ t('clearTaskFilters') }}
        </button>
      </div>
      <div v-if="!items.length" class="empty-card">
        <Icon name="task_list_square_ltr" :size="32" />
        <strong>{{ t(hasFilters ? 'noMatchingTasks' : 'emptyTasks') }}</strong>
        <button v-if="hasFilters" class="button small" @click="clearFilters">
          {{ t('clearTaskFilters') }}
        </button>
      </div>
      <div v-else ref="list" class="task-table-scroll">
        <table class="data-table task-table">
          <thead>
            <tr>
              <th>{{ t('name') }}</th>
              <th class="task-state-col">{{ t('state') }}</th>
              <th>{{ t('details') }}</th>
              <th class="task-actions-col" />
            </tr>
          </thead>
          <tbody>
            <tr v-for="job in items" :key="job.id">
              <td class="task-identity">
                <strong>{{ job.title }}</strong>
                <span
                  v-if="
                    observationName(job.params.target_observation_id || job.params.observation_id)
                  "
                  class="muted"
                >
                  {{
                    observationName(job.params.target_observation_id || job.params.observation_id)
                  }}
                </span>
                <time class="mono muted" :datetime="job.created_at">{{
                  time(job.created_at)
                }}</time>
              </td>
              <td class="task-state-col">
                <span class="status-tag" :class="job.state">{{ t(job.state as TextKey) }}</span>
                <div
                  v-if="isActive(job)"
                  class="task-progress"
                  :aria-label="`${t('progress')} ${progress(job)}%`"
                >
                  <div class="progress-bar"><i :style="{ width: `${progress(job)}%` }" /></div>
                  <small class="mono">{{ progress(job) }}%</small>
                </div>
              </td>
              <td class="task-feedback muted">
                <div
                  v-if="job.message.trim() !== t(job.state as TextKey)"
                  class="task-message"
                  :class="{ clamped: hasDetails(job) }"
                >
                  {{ job.message }}
                </div>
                <details v-if="hasDetails(job)" class="task-details">
                  <summary>
                    {{ t('details')
                    }}<template v-if="job.result?.items?.length">
                      · {{ job.result.items.length }}</template
                    >
                  </summary>
                  <p v-if="job.message">{{ job.message }}</p>
                  <pre v-if="job.error_detail || job.error_code">{{
                    job.error_detail || job.error_code
                  }}</pre>
                  <p v-if="job.result?.output_path" class="mono">{{ job.result.output_path }}</p>
                  <div
                    v-for="(item, index) in job.result?.items || []"
                    :key="index"
                    class="task-result-item"
                  >
                    <span class="status-tag" :class="String(item.state)">{{
                      t(item.state as TextKey)
                    }}</span>
                    {{ item.plot_code || index + 1 }}
                    {{ item.message || item.output_path || item.dataset_id }}
                  </div>
                </details>
              </td>
              <td class="actions">
                <button
                  v-if="isActive(job)"
                  class="button small"
                  @click="store.perform(() => cancel(job))"
                >
                  {{ t('cancel') }}
                </button>
                <button
                  v-if="(job.result?.pending || jobOutputTarget(job)) && job.state === 'succeeded'"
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
  </div>
</template>

<style scoped>
.task-center {
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
  container-type: inline-size;
  container-name: task-center;
}
.task-center > .task-center-tabs {
  flex: none;
  align-self: flex-start;
  margin-bottom: 0;
}
.task-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  flex: none;
}
.task-search {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1 1 180px;
  min-width: 140px;
  max-width: 360px;
  padding: 0 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  color: var(--yz-muted);
  background: var(--yz-surface);
}
.task-search:focus-within {
  border-color: var(--yz-accent);
}
.task-search input {
  width: 100%;
  min-width: 0;
  height: 32px;
  padding: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--yz-text);
  font: inherit;
}
.task-state-filter {
  width: 126px;
}
.task-count {
  color: var(--yz-muted);
  white-space: nowrap;
  font-size: 12px;
}
.task-table-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.task-table {
  table-layout: fixed;
}
.task-table th:first-child {
  width: 34%;
}
.task-table th {
  z-index: 1;
}
.task-table td {
  padding-block: 12px;
  vertical-align: top;
  overflow-wrap: anywhere;
}
.task-table .task-state-col {
  width: 112px;
}
.task-table .task-actions-col {
  width: 96px;
}
.task-table .status-tag {
  display: inline-block;
  white-space: nowrap;
}
.task-identity strong,
.task-identity > span,
.task-identity time {
  display: block;
}
.task-identity strong {
  font-weight: 600;
}
.task-identity > span,
.task-identity time {
  margin-top: 4px;
  font-size: 11px;
}
.task-progress {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
}
.task-progress .progress-bar {
  flex: 1;
  min-width: 0;
}
.task-message {
  line-height: 1.5;
}
.task-message.clamped {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.task-details {
  margin-top: 5px;
  user-select: text;
}
.task-details summary {
  width: fit-content;
  cursor: pointer;
  color: var(--yz-accent);
}
.task-details p,
.task-details pre {
  margin: 8px 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 11px;
}
.task-result-item {
  padding-block: 6px;
  border-bottom: 1px solid var(--yz-border);
  line-height: 1.5;
}
.task-center > .log-view {
  flex: 1;
  min-height: 0;
  max-height: none;
}
@container task-center (max-width: 620px) {
  .task-table,
  .task-table tbody,
  .task-table td {
    display: block;
    width: auto;
  }
  .task-table thead {
    display: none;
  }
  .task-table tr {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 10px 16px;
    padding: 12px 4px;
    border-bottom: 1px solid var(--yz-border);
  }
  .task-table td {
    padding: 0;
    border: 0;
  }
  .task-table .task-state-col {
    width: 100px;
    text-align: right;
  }
  .task-feedback {
    grid-column: 1 / -1;
  }
  .task-table .actions {
    grid-column: 2;
  }
  .task-table .actions:empty {
    display: none;
  }
}
</style>
