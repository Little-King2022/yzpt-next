<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { useModelops, type CvRecord } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import MetricChart from '../MetricChart.vue'
import TrainDialog from '../dialogs/TrainDialog.vue'
import RegisterDialog from '../dialogs/RegisterDialog.vue'
import { formatNumber, mt } from '../zh-CN'
import { headlineTrainingMetric } from '../metrics'

const store = useModelops(),
  workbench = useWorkbench()
const detail = computed(() => store.detail)
const training = ref(false)
const registering = ref<CvRecord | null>(null)
const selectedRun = ref('')
const runs = computed(() => [...(detail.value?.training_runs ?? [])].reverse().map((run) => {
  const job = store.jobFor(String(run.data.job_id ?? ''))
  if (!job) return run
  return { ...run, job_state: job.state, job_progress: job.progress, job_message: job.message }
}))
watch(
  runs,
  (value) => {
    if (!value.some((run) => run.id === selectedRun.value)) selectedRun.value = value[0]?.id ?? ''
  },
  { immediate: true },
)
watch(
  selectedRun,
  (id) => {
    if (id) void workbench.perform(() => store.loadMetrics(id))
  },
  { immediate: true },
)
const metrics = computed(() => store.metrics[selectedRun.value] ?? [])
const selectedRunDetail = computed(() => runs.value.find((run) => run.id === selectedRun.value))
const recipe = computed(
  () => (selectedRunDetail.value?.data.recipe ?? {}) as Record<string, unknown>,
)
const metricLabel = (key: string) => {
  if (key.startsWith('train/')) return `${mt('training')} · ${key.slice(6)}`
  if (key.startsWith('val/')) return `${mt('evaluation')} · ${key.slice(4)}`
  return key.replace(/^metrics\//, '')
}
const metricSeries = computed(() => {
  const keys = new Set<string>()
  for (const row of metrics.value) for (const key of Object.keys(row.metrics ?? {})) keys.add(key)
  const priority = (key: string) => {
    if (/mAP50-95|mAP50\(|accuracy_top1|mIoU|IoU\(/.test(key)) return 0
    if (/precision|recall|accuracy|dice/.test(key)) return 1
    if (/loss/.test(key)) return 2
    return 3
  }
  return [...keys]
    .sort((left, right) => priority(left) - priority(right) || left.localeCompare(right))
    .map((key) => ({
      key,
      label: metricLabel(key),
      points: metrics.value
        .filter((row) => !row.final && typeof row.metrics?.[key] === 'number')
        .map((row) => ({ x: row.epoch ?? 0, y: row.metrics[key] })),
    }))
    .filter((item) => item.points.length)
})
const runtimeReady = computed(() => store.runtime?.state === 'installed')
const latest = (id: string) => (store.metrics[id] ?? []).at(-1)
const passed = (candidate: CvRecord) => {
  const evaluation = detail.value?.evaluations.find(
    (item) => item.id === candidate.data.latest_evaluation_id,
  )
  return Boolean((evaluation?.data.parity as Record<string, unknown> | undefined)?.passed)
}
const valMetric = (candidate: CvRecord) => {
  return headlineTrainingMetric(candidate.data.val_metrics as Record<string, number> | undefined)
}
async function evaluate(candidate: CvRecord) {
  const job = await workbench.perform(() => store.evaluate(candidate.id))
  if (job) ElMessage.success(mt('evaluationSubmitted'))
}
const evaluating = (candidate: CvRecord) =>
  store.jobs.some(
    (job) =>
      ['queued', 'running'].includes(job.state) &&
      ((job.params as Record<string, unknown>)?.candidate as Record<string, unknown> | undefined)
        ?.id === candidate.id,
  )
</script>

<template>
  <div v-if="detail" class="cv-view">
    <div class="toolbar">
      <button
        type="button"
        class="button primary small"
        :disabled="!runtimeReady || !detail.splits.length"
        @click="training = true"
      >
        <Icon name="play" :size="14" />{{ mt('startTraining') }}
      </button>
    </div>
    <div v-if="!runs.length" class="empty">
      <Icon name="data_usage" :size="26" />
      <span>{{ mt('noRuns') }}</span>
    </div>
    <table v-else class="cv-table">
      <thead>
        <tr>
          <th>{{ mt('training') }}</th>
          <th>{{ mt('split') }}</th>
          <th />
          <th class="num">{{ mt('epoch') }}</th>
          <th class="num">{{ mt('headlineMetric') }}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="run in runs"
          :key="run.id"
          class="clickable"
          :class="{ selected: run.id === selectedRun }"
          @click="selectedRun = run.id"
        >
          <td>{{ run.name }}</td>
          <td>{{ detail.splits.find((item) => item.id === run.data.split_id)?.name ?? '—' }}</td>
          <td>
            <span class="status-tag" :class="run.job_state ?? ''">{{ run.job_message }}</span>
            <progress v-if="run.job_state === 'running'" :value="run.job_progress ?? 0" max="1" />
          </td>
          <td class="num">
            {{ latest(run.id)?.epoch ?? '—'
            }}<template v-if="latest(run.id)?.epochs"> / {{ latest(run.id)?.epochs }}</template>
          </td>
          <td class="num">{{ formatNumber(headlineTrainingMetric(latest(run.id)?.metrics)) }}</td>
          <td class="actions">
            <button
              v-if="run.job_state === 'running' || run.job_state === 'queued'"
              type="button"
              class="button small"
              @click.stop="workbench.perform(() => store.cancelJob(String(run.data.job_id)))"
            >
              {{ mt('cancel') }}
            </button>
            <button
              v-if="run.resumable"
              type="button"
              class="button small"
              :disabled="!runtimeReady"
              @click.stop="workbench.perform(() => store.resume(run.id))"
            >
              {{ mt('resume') }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
    <section v-if="metricSeries.length" class="metrics-section">
      <div class="section-head">
        <h3>{{ mt('trainingMetrics') }}</h3>
        <span>{{ metricSeries.length }}</span>
      </div>
      <div class="metric-grid">
        <MetricChart
          v-for="series in metricSeries"
          :key="series.key"
          :points="series.points"
          :label="series.label"
        />
      </div>
    </section>
    <dl v-if="selectedRunDetail" class="run-facts">
      <div>
        <dt>{{ mt('baseModel') }}</dt>
        <dd>
          {{ selectedRunDetail.data.base_repo ?? '—' }} /
          {{ selectedRunDetail.data.base_file ?? '—' }}
        </dd>
      </div>
      <div>
        <dt>{{ mt('recipe') }}</dt>
        <dd>
          {{ recipe.imgsz ?? '—' }} px · {{ recipe.batch ?? '—' }} batch ·
          {{ recipe.epochs ?? '—' }} epoch · seed {{ recipe.seed ?? '—' }}
        </dd>
      </div>
      <div>
        <dt>{{ mt('device') }}</dt>
        <dd>{{ recipe.device ?? '—' }}</dd>
      </div>
      <div>
        <dt>{{ mt('updatedAt') }}</dt>
        <dd>{{ selectedRunDetail.updated_at.slice(0, 19).replace('T', ' ') }}</dd>
      </div>
    </dl>

    <h3>{{ mt('candidates') }}</h3>
    <div v-if="!detail.candidates.length" class="empty small">{{ mt('noCandidates') }}</div>
    <table v-else class="cv-table">
      <thead>
        <tr>
          <th>{{ mt('candidate') }}</th>
          <th class="num">{{ mt('val') }} mAP50</th>
          <th class="num">{{ mt('epochs') }}</th>
          <th>{{ mt('evaluation') }}</th>
          <th class="num">{{ mt('modelSizeBytes') }}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <tr v-for="candidate in [...detail.candidates].reverse()" :key="candidate.id">
          <td>{{ candidate.name }}</td>
          <td class="num">{{ formatNumber(valMetric(candidate)) }}</td>
          <td class="num">{{ candidate.data.completed_epoch ?? '—' }}</td>
          <td>
            <span v-if="candidate.data.registered_model_id" class="status-tag passed">{{
              mt('registered')
            }}</span>
            <span
              v-else-if="candidate.data.latest_evaluation_id"
              class="status-tag"
              :class="passed(candidate) ? 'passed' : 'warning'"
            >
              {{ mt(passed(candidate) ? 'parityPassed' : 'parityFailed') }}
            </span>
            <span v-else class="status-tag">{{ mt('unverified') }}</span>
          </td>
          <td class="num">
            {{
              candidate.data.size_bytes
                ? `${formatNumber(Number(candidate.data.size_bytes) / 1048576, 1)} MB`
                : '—'
            }}
          </td>
          <td class="actions">
            <button
              type="button"
              class="button small"
              :disabled="!runtimeReady || evaluating(candidate)"
              @click="evaluate(candidate)"
            >
              {{ mt('evaluate') }}
            </button>
            <button
              type="button"
              class="button small primary"
              :disabled="!passed(candidate) || !!candidate.data.registered_model_id"
              @click="registering = candidate"
            >
              {{ mt('register') }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
    <TrainDialog v-model="training" :splits="detail.splits" />
    <RegisterDialog
      :model-value="!!registering"
      :candidate-id="registering?.id ?? ''"
      :semantic="detail.task.task_type === 'semantic_segmentation'"
      :default-name="`${detail.task.name} ${registering?.name ?? ''}`.trim()"
      @update:model-value="(value: boolean) => !value && (registering = null)"
    />
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.metrics-section {
  display: grid;
  gap: 8px;
}
.section-head {
  display: flex;
  align-items: center;
  gap: 7px;
}
.section-head h3 {
  margin: 0;
  color: var(--yz-text);
  font-size: var(--yz-fs-sm);
}
.section-head span {
  color: var(--yz-faint);
  font-size: var(--yz-fs-xs);
}
.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
}
.run-facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
  margin: 0;
}
.run-facts div {
  display: grid;
  gap: 3px;
  padding: 9px 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
}
.run-facts dt {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.run-facts dd {
  margin: 0;
  font-size: var(--yz-fs-sm);
}
.empty.small {
  padding: 12px 0;
  font-size: var(--yz-fs-sm);
}
td progress {
  width: 80px;
  margin-left: 6px;
  vertical-align: middle;
}
</style>
