<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { formatJson, toolLabel } from './toolNames'
import { useWorkbench } from '../stores/workbench'
import { useAgentic } from './workspace'
import { jobOutputTarget } from '../app/jobOutput'

type Task = components['schemas']['TaskView']
const props = defineProps<{ task: Task }>()
defineEmits<{ (e: 'close'): void }>()
const workbench = useWorkbench(),
  panel = useAgentic()
const stream = ref<'stdout' | 'stderr'>('stdout')
const logs = ref<Record<'stdout' | 'stderr', { text: string; next: number | null; size: number } | null>>({
  stdout: null,
  stderr: null,
})
const execution = computed(() => props.task.execution)
const job = computed(() => workbench.jobs.find((item) => item.id === props.task.job_id))
const output = computed(() => job.value && jobOutputTarget(job.value))
const batchJobs = computed(() => (props.task.job_ids || []).map((id) => ({
  id, job: workbench.jobs.find((item) => item.id === id),
})))
async function load(which: 'stdout' | 'stderr', more = false) {
  if (!execution.value) return
  const current = logs.value[which]
  const page = unwrap(
    await api().GET('/api/v1/agent/runs/{run_id}/executions/{execution_id}/logs/{stream}', {
      params: {
        path: { run_id: props.task.run_id, execution_id: execution.value.execution_id, stream: which },
        query: { offset: more && current?.next ? current.next : 0, limit: 65536 },
      },
    }),
  )
  logs.value[which] = {
    text: (more && current ? current.text : '') + page.text,
    next: page.next_offset ?? null,
    size: page.size_bytes,
  }
}
watch(
  () => [props.task.id, execution.value?.execution_id, stream.value] as const,
  () => {
    if (execution.value && !logs.value[stream.value]) void workbench.perform(() => load(stream.value))
  },
  { immediate: true },
)
watch(
  () => props.task.id,
  () => (logs.value = { stdout: null, stderr: null }),
)
const duration = computed(() => {
  if (!props.task.started_at || !props.task.finished_at) return ''
  const seconds = (Date.parse(props.task.finished_at) - Date.parse(props.task.started_at)) / 1000
  return seconds < 60 ? `${seconds.toFixed(1)} s` : `${Math.round(seconds / 60)} min`
})
const time = (value?: string | null) => (value ? new Date(value).toLocaleTimeString('zh-CN') : '—')
const statusKey: Record<string, TextKey> = {
  running: 'running',
  awaiting_approval: 'waiting_approval',
  succeeded: 'completed',
  failed: 'failed',
  cancelled: 'cancelled',
}
</script>
<template>
  <section class="task-detail" :data-task="task.id">
    <header>
      <button class="agent-icon-button small" :aria-label="t('close')" @click="$emit('close')"><Icon name="arrow_left" :size="15" /></button>
      <strong>{{ task.kind === 'subagent' ? t('agentToolDelegate') : toolLabel(task.tool_name, task.input) }}</strong>
      <span class="status-tag" :class="task.status === 'succeeded' ? 'completed' : task.status">{{ t((task.job_id || task.batch_id) && task.status === 'succeeded' ? 'toolAccepted' : statusKey[task.status]) }}</span>
    </header>
    <dl class="task-facts">
      <dt>{{ t('startedAt') }}</dt><dd>{{ time(task.started_at) }}</dd>
      <dt>{{ t('finishedAt') }}</dt><dd>{{ time(task.finished_at) }}<span v-if="duration" class="muted"> ({{ duration }})</span></dd>
      <template v-if="execution">
        <dt>{{ t('agentExitCode') }}</dt><dd>{{ execution.exit_code ?? '—' }}</dd>
      </template>
      <template v-if="task.job_id">
        <dt>{{ t('navJobs') }}</dt>
        <dd>
          <button class="button small" @click="panel.openEntity('job', task.job_id!)">
            {{ job?.title || task.job_id }}
          </button>
          <span v-if="job" class="status-tag" :class="job.state">{{ t(job.state as TextKey) }}</span>
          <button v-if="output" class="button small" @click="panel.openEntity(output.type, output.id)">{{ t('viewResult') }}</button>
          <p v-if="job?.message">{{ job.message }}</p>
        </dd>
      </template>
      <template v-if="task.batch_id">
        <dt>{{ t('refMeasurementBatch') }}</dt>
        <dd><button class="button small" @click="panel.openEntity('measurement_batch', task.batch_id!)">{{ t('viewResult') }}</button></dd>
        <dt v-if="batchJobs.length">{{ t('navJobs') }}</dt>
        <dd v-if="batchJobs.length" class="ph-stack">
          <div v-for="item in batchJobs" :key="item.id">
            <button class="button small" @click="panel.openEntity('job', item.id)">{{ item.job?.title || item.id }}</button>
            <span v-if="item.job" class="status-tag" :class="item.job.state">{{ t(item.job.state as TextKey) }}</span>
          </div>
        </dd>
      </template>
    </dl>
    <p v-if="task.error" class="turn-error"><Icon name="error_circle" :size="14" />{{ task.error }}</p>
    <p v-if="task.title" class="task-title">{{ task.title }}</p>
    <details v-if="task.input != null" open>
      <summary>{{ t('taskInput') }}</summary>
      <pre>{{ typeof task.input === 'string' ? task.input : JSON.stringify(task.input, null, 2) }}</pre>
    </details>
    <details v-if="task.output_preview" :open="!execution">
      <summary>{{ t('taskOutput') }}</summary>
      <pre>{{ formatJson(task.output_preview) }}</pre>
    </details>
    <section v-if="execution" class="log-viewer">
      <div class="segmented" role="tablist" :aria-label="t('executionLog')">
        <button v-for="which in ['stdout', 'stderr'] as const" :key="which" role="tab" :aria-selected="stream === which" :class="{ active: stream === which }" @click="stream = which">
          {{ which }}<span class="muted"> {{ which === 'stdout' ? execution.stdout_bytes : execution.stderr_bytes }} B</span>
        </button>
      </div>
      <pre class="log-text" :class="stream">{{ logs[stream]?.text }}</pre>
      <button v-if="logs[stream]?.next != null" class="button small" @click="workbench.perform(() => load(stream, true))">{{ t('loadMore') }}</button>
    </section>
    <ul v-if="task.artifact_ids?.length" class="task-artifacts">
      <li v-for="id in task.artifact_ids" :key="id">
        <button class="context-token file" @click="panel.openPreview({ kind: 'artifact', id })"><Icon name="document" :size="13" />{{ id }}</button>
      </li>
    </ul>
  </section>
</template>
