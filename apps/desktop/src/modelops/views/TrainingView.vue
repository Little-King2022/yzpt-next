<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { confirmAction } from '../../app/confirm'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import MetricChart from '../MetricChart.vue'
import TrainDialog from '../dialogs/TrainDialog.vue'
import FeaturesView from './FeaturesView.vue'
import { formatNumber, mt } from '../zh-CN'
import { headlineTrainingMetric } from '../metrics'

const store = useModelops(),
  workbench = useWorkbench()
const detail = computed(() => store.detail)
const training = ref(false)
const selectedRun = ref('')
const hoverEpoch = ref<number | null>(null)
const supportsFeatures = computed(() =>
  ['image_classification', 'semantic_segmentation'].includes(detail.value?.task.task_type ?? ''),
)
const activeSub = computed(() => (supportsFeatures.value ? store.trainingSub : 'runs'))
const runs = computed(() =>
  [...(detail.value?.training_runs ?? [])].reverse().map((run) => {
    const job = store.jobFor(String(run.data.job_id ?? ''))
    if (!job) return run
    return { ...run, job_state: job.state, job_progress: job.progress, job_message: job.message }
  }),
)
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
    hoverEpoch.value = null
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
const installing = computed(() =>
  store.activeJobs.find((job) => (job.params as Record<string, unknown>)?.op === 'runtime_install'),
)
const latest = (id: string) => (store.metrics[id] ?? []).at(-1)
async function installRuntime() {
  try {
    await confirmAction(`${mt('runtime')} · PyTorch · Ultralytics`, mt('installRuntime'))
  } catch {
    return
  }
  const job = await workbench.perform(store.installRuntime)
  if (job) ElMessage.success(mt('installSubmitted'))
}
</script>

<template>
  <div v-if="detail" class="cv-view">
    <div class="toolbar train-toolbar">
      <button
        v-if="!runtimeReady"
        type="button"
        class="button primary"
        :disabled="!!installing || !store.runtime?.spec_available"
        @click="installRuntime"
      >
        <Icon name="arrow_download" :size="16" />{{ mt('installRuntime') }}
      </button>
      <button
        v-else-if="!detail.splits.length"
        type="button"
        class="button primary"
        @click="store.openView('datasets')"
      >
        <Icon name="arrow_right" :size="16" />{{ mt('goToPrepareSplit') }}
      </button>
      <button
        v-else
        type="button"
        class="button primary"
        @click="training = true"
      >
        <Icon name="play" :size="16" />{{ mt('startTraining') }}
      </button>

      <div v-if="supportsFeatures" class="sub-switch">
        <button
          type="button"
          :class="{ active: activeSub === 'runs' }"
          @click="store.trainingSub = 'runs'"
        >
          {{ mt('runsSub') }}
        </button>
        <button
          type="button"
          :class="{ active: activeSub === 'features' }"
          @click="store.trainingSub = 'features'"
        >
          {{ mt('featuresSub') }}
        </button>
      </div>
    </div>

    <FeaturesView v-if="activeSub === 'features'" />
    <template v-else>
      <div v-if="!runs.length" class="empty">
        <Icon name="data_usage" :size="26" />
        <span>{{ mt('noRuns') }}</span>
      </div>
      <div v-else class="scroll-table">
        <table class="cv-table">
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
      </div>
      <section v-if="metricSeries.length" class="metrics-section">
        <div class="section-head">
          <h3>{{ mt('trainingMetrics') }}</h3>
          <span>{{ metricSeries.length }}</span>
          <span class="head-spacer" />
          <button
            v-if="metricSeries.length > 1"
            type="button"
            class="link-pill"
            :class="{ active: store.chartLinked }"
            :aria-pressed="store.chartLinked"
            @click="store.chartLinked = !store.chartLinked"
          >
            <Icon name="arrow_swap" :size="13" />
            <span>{{ mt('linkCharts') }}</span>
          </button>
        </div>
        <div class="metric-grid">
          <MetricChart
            v-for="series in metricSeries"
            :key="series.key"
            :points="series.points"
            :label="series.label"
            :linked="store.chartLinked"
            :hover-x="hoverEpoch"
            @update:hover-x="hoverEpoch = $event"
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

      <div v-if="detail.candidates.length" class="candidate-jump">
        <span>{{ mt('taskCandidates') }} · {{ detail.candidates.length }}</span>
        <button
          type="button"
          class="button small"
          @click="store.openView('evaluation')"
        >
          {{ mt('goToEvaluation') }}
        </button>
      </div>
    </template>
    <TrainDialog v-model="training" :splits="detail.splits" />
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.train-toolbar {
  justify-content: space-between;
  flex-wrap: wrap;
}
.sub-switch {
  display: inline-flex;
  gap: 3px;
  padding: 3px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.sub-switch button {
  height: 26px;
  padding: 0 10px;
  border: 0;
  border-radius: calc(var(--yz-radius) - 2px);
  background: transparent;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  cursor: pointer;
}
.sub-switch button.active {
  background: var(--yz-panel);
  color: var(--yz-text);
  font-weight: 500;
}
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
.head-spacer {
  flex: 1;
}
.link-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
  color: var(--yz-muted);
  font: inherit;
  font-size: var(--yz-fs-xs);
  cursor: pointer;
  transition:
    background 120ms var(--yz-ease),
    color 120ms var(--yz-ease),
    border-color 120ms var(--yz-ease);
}
.link-pill:hover {
  color: var(--yz-text);
  border-color: var(--yz-border-strong);
}
.link-pill.active {
  background: var(--yz-accent-soft);
  border-color: color-mix(in srgb, var(--yz-accent) 36%, var(--yz-border));
  color: var(--yz-accent);
  font-weight: 500;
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
.candidate-jump {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
  font-size: var(--yz-fs-sm);
}
td progress {
  width: 80px;
  margin-left: 6px;
  vertical-align: middle;
}
</style>
