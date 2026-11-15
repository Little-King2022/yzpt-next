<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { ref } from 'vue'
import { useWorkbench, type Job, type Collection } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
const store = useWorkbench()
const tab = ref('tasks'),
  logs = ref<string[]>([])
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
function preview(job: Job) {
  if (job.params.observation_id === store.observationId)
    store.pending = job.result!.pending as Collection
}
</script>
<template>
  <div class="task-panel">
    <div class="panel-tabs task-tabs">
      <button :class="{ active: tab === 'tasks' }" @click="tab = 'tasks'">{{ t('tasks') }}</button
      ><button :class="{ active: tab === 'logs' }" @click="store.perform(showLogs)">
        {{ t('logs') }}
      </button>
    </div>
    <pre v-if="tab === 'logs'" class="json-details logs">{{ logs.join('') }}</pre>
    <div v-else-if="!store.jobs.length" class="inline-empty">
      <Icon name="task_list_square_ltr" />{{ t('emptyTasks') }}
    </div>
    <table v-else class="task-table">
      <thead>
        <tr>
          <th>{{ t('name') }}</th>
          <th>{{ t('state') }}</th>
          <th>{{ t('progress') }}</th>
          <th>{{ t('details') }}</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="job in [...store.jobs].reverse()" :key="job.id">
          <td>{{ job.title }}</td>
          <td>
            <span class="status-tag" :class="job.state">{{ t(job.state as TextKey) }}</span>
          </td>
          <td>
            <progress :value="job.progress" max="1" /><small
              >{{ Math.round(job.progress * 100) }}%</small
            >
          </td>
          <td>{{ job.message }}</td>
          <td>
            <button
              v-if="['queued', 'running'].includes(job.state)"
              @click="store.perform(() => cancel(job))"
            >
              {{ t('cancel') }}</button
            ><button
              v-if="job.result?.pending && job.params.observation_id === store.observationId"
              @click="preview(job)"
            >
              {{ t('preview') }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
