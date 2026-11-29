<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Icon from '../app/Icon.vue'
import { parseTime, useNow } from '../agentic/time'
import { useModelops, type CvJob, type CvRecord } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import CvEffectPreviewStrip from './CvEffectPreviewStrip.vue'
import MetricChart from './MetricChart.vue'
import {
  formatCompactDuration,
  summarizeEvaluationEffect,
  summarizeTrainingEffect,
} from './turnMonitor'
import { mt, type ModelopsKey } from './zh-CN'

const props = defineProps<{ jobs: CvJob[] }>()

const store = useModelops()
const workbench = useWorkbench()
const clock = useNow()
const expandedCharts = ref<Record<string, boolean>>({})
const hoverEpochs = ref<Record<string, number | null>>({})

function jobOp(job: CvJob): string {
  return String((job.params as Record<string, unknown>)?.op ?? '')
}

function trainingRunId(job: CvJob): string {
  return String((job.params as Record<string, unknown>)?.training_run_id ?? '')
}

function evaluationId(job: CvJob): string {
  const params = (job.params ?? {}) as Record<string, unknown>
  if (typeof params.evaluation_id === 'string' && params.evaluation_id) return params.evaluation_id
  const result = (job.result ?? {}) as Record<string, unknown>
  const evalObj = result.evaluation as { id?: unknown } | undefined
  return typeof evalObj?.id === 'string' ? evalObj.id : ''
}

function taskTypeFor(job: CvJob): string | undefined {
  const params = (job.params ?? {}) as Record<string, unknown>
  if (typeof params.task_type === 'string') return params.task_type
  const candidate = params.candidate as Record<string, unknown> | undefined
  if (typeof candidate?.task_type === 'string') return candidate.task_type
  return store.detail?.task.task_type ?? store.selectedTask?.task_type
}

function recipeChips(job: CvJob): string[] {
  const params = (job.params ?? {}) as Record<string, unknown>
  const recipe = (params.recipe ?? {}) as Record<string, unknown>
  const chips: string[] = []
  const family = String(recipe.family ?? '')
  const baseRepo = typeof recipe.base_repo === 'string' ? recipe.base_repo.split('/').pop() : ''
  if (family && baseRepo) chips.push(`${family} · ${baseRepo}`)
  else if (family) chips.push(family)
  if (typeof recipe.imgsz === 'number') chips.push(`${recipe.imgsz} px`)
  if (typeof recipe.batch === 'number') chips.push(`batch ${recipe.batch}`)
  const splitId = typeof params.split_id === 'string' ? params.split_id : ''
  const split = store.detail?.splits.find((item) => item.id === splitId)
  const counts = (split?.data.counts ?? undefined) as Record<string, number> | undefined
  if (counts && typeof counts.train === 'number' && typeof counts.val === 'number') {
    chips.push(`${mt('train')} ${counts.train} / ${mt('val')} ${counts.val}`)
  }
  return chips
}

function evaluationRecordFor(job: CvJob): CvRecord | Record<string, unknown> | null {
  const id = evaluationId(job)
  const fromDetail = id ? store.detail?.evaluations.find((item) => item.id === id) : undefined
  if (fromDetail) return fromDetail
  const result = (job.result ?? {}) as Record<string, unknown>
  const fromJob = result.evaluation
  return fromJob && typeof fromJob === 'object' ? (fromJob as Record<string, unknown>) : null
}

const entries = computed(() =>
  props.jobs
    .filter((job) => {
      const op = jobOp(job)
      if (op === 'train' || op === 'evaluate') return true
      return job.state === 'queued' || job.state === 'running'
    })
    .map((job) => {
      const op = jobOp(job)
      const runId = trainingRunId(job)
      const evalId = evaluationId(job)
      const taskType = taskTypeFor(job)
      const candidate = runId
        ? store.detail?.candidates.find((item) => item.data.training_run_id === runId)
        : undefined
      const fallbackMetrics = (candidate?.data.val_metrics ?? undefined) as
        | Record<string, number>
        | undefined
      const train =
        op === 'train'
          ? summarizeTrainingEffect(store.metrics[runId] ?? [], taskType, fallbackMetrics)
          : null
      const evalRec = op === 'evaluate' ? evaluationRecordFor(job) : null
      const evaluation = evalRec ? summarizeEvaluationEffect(evalRec, taskType) : null
      const resumable = Boolean(
        runId && store.detail?.training_runs.find((item) => item.id === runId)?.resumable,
      )
      return {
        job,
        op,
        runId,
        evalId,
        chips: op === 'train' ? recipeChips(job) : [],
        train,
        evaluation,
        resumable,
      }
    }),
)

// Hydrate per-epoch metrics on mount (mid-run or history) and when a finished run still lacks rows.
watch(
  () =>
    entries.value
      .filter((item) => item.op === 'train')
      .map((item) => `${item.runId}:${item.job.state}`)
      .join('|'),
  () => {
    for (const item of entries.value) {
      if (item.op !== 'train' || !item.runId) continue
      const existing = store.metrics[item.runId]
      if (!existing || (item.job.state === 'succeeded' && !existing.some((row) => row.final))) {
        void store.loadMetrics(item.runId).catch(() => undefined)
      }
    }
  },
  { immediate: true },
)

function jobElapsed(job: CvJob, metricSeconds?: number | null): string {
  if (typeof metricSeconds === 'number' && metricSeconds > 0 && job.state !== 'running') {
    return formatCompactDuration(metricSeconds)
  }
  const start = parseTime(job.started_at || job.created_at)
  const end = job.finished_at
    ? parseTime(job.finished_at)
    : job.state === 'running' || job.state === 'queued'
      ? clock.value
      : null
  if (start !== null && end !== null && end >= start) {
    return formatCompactDuration((end - start) / 1000)
  }
  return formatCompactDuration(metricSeconds)
}

function stateLabel(job: CvJob): string {
  if (job.state === 'running') return job.message || mt('running')
  const key = job.state as ModelopsKey
  return key in { queued: 1, succeeded: 1, failed: 1, cancelled: 1 } ? mt(key) : job.message
}

function openWorkspaceTab(target: 'training' | 'evaluation') {
  store.openView(target)
  if (store.layout === 'agent') store.layout = 'split'
}
</script>

<template>
  <div v-if="entries.length" class="cv-turn-monitors" data-testid="cv-turn-monitors">
    <section
      v-for="entry in entries"
      :key="entry.job.id"
      class="cv-monitor-card"
      :class="[entry.job.state, entry.op]"
      :data-job-id="entry.job.id"
      :data-job-op="entry.op"
    >
      <!-- 1. Training Job Card -->
      <template v-if="entry.op === 'train' && entry.train">
        <header class="monitor-head">
          <span class="state-dot" :class="entry.job.state" />
          <strong class="monitor-title">{{ entry.job.title }}</strong>
          <span v-for="chip in entry.chips" :key="chip" class="meta-chip">{{ chip }}</span>
          <span class="spacer" />
          <span class="status-tag" :class="entry.job.state">{{ stateLabel(entry.job) }}</span>
          <button
            v-if="entry.job.state === 'queued' || entry.job.state === 'running'"
            type="button"
            class="button small"
            @click="workbench.perform(() => store.cancelJob(entry.job.id))"
          >
            {{ mt('cancel') }}
          </button>
          <button
            v-else-if="entry.resumable"
            type="button"
            class="button small"
            @click="workbench.perform(() => store.resume(entry.runId))"
          >
            {{ mt('resume') }}
          </button>
          <button
            type="button"
            class="agent-icon-button small"
            :aria-label="mt('openTrainingTab')"
            :title="mt('openTrainingTab')"
            @click="openWorkspaceTab('training')"
          >
            <Icon name="open" :size="14" />
          </button>
        </header>

        <div
          v-if="
            entry.job.state === 'queued' || entry.job.state === 'running' || entry.job.progress < 1
          "
          class="progress-block"
          role="status"
        >
          <div class="progress-track" :aria-label="entry.job.title">
            <div
              class="progress-fill"
              :class="{ live: entry.job.state === 'running' }"
              :style="{
                width: `${Math.max(2, Math.min(100, Math.round(entry.job.progress * 100)))}%`,
              }"
            />
          </div>
          <div class="progress-meta">
            <span>
              {{ entry.job.message }} ·
              {{ Math.round(Math.min(1, Math.max(0, entry.job.progress)) * 100) }}%
            </span>
            <span class="spacer" />
            <span v-if="jobElapsed(entry.job, entry.train.elapsedSeconds)">
              {{ mt('elapsed') }} {{ jobElapsed(entry.job, entry.train.elapsedSeconds) }}
            </span>
            <span v-if="entry.job.state === 'running' && entry.train.etaSeconds">
              · {{ mt('eta') }} {{ formatCompactDuration(entry.train.etaSeconds) }}
            </span>
          </div>
        </div>

        <div v-if="entry.train.kpis.length" class="kpi-grid" data-testid="cv-train-kpis">
          <div
            v-for="kpi in entry.train.kpis"
            :key="kpi.key"
            class="kpi-box"
            :class="{ primary: kpi.primary }"
          >
            <div class="kpi-top">
              <span class="kpi-label">{{ kpi.label }}</span>
              <span
                v-if="kpi.delta"
                class="kpi-delta"
                :class="{ up: kpi.deltaPositive, down: kpi.deltaPositive === false }"
              >
                {{ kpi.delta }}
              </span>
            </div>
            <strong class="kpi-value">{{ kpi.value }}</strong>
            <span v-if="kpi.sub" class="kpi-sub">{{ kpi.sub }}</span>
          </div>
        </div>

        <div v-if="entry.train.series.length" class="charts-block" data-testid="cv-train-charts">
          <div class="charts-head">
            <span class="charts-title">{{ mt('trainingMetrics') }}</span>
            <span class="spacer" />
            <button
              v-if="entry.train.series.length > 1"
              type="button"
              class="link-pill"
              :class="{ active: store.chartLinked }"
              :aria-pressed="store.chartLinked"
              @click="store.chartLinked = !store.chartLinked"
            >
              <Icon name="arrow_swap" :size="12" />
              <span>{{ mt('linkCharts') }}</span>
            </button>
            <button
              v-if="entry.train.series.length > 2"
              type="button"
              class="link-toggle"
              @click="expandedCharts[entry.job.id] = !expandedCharts[entry.job.id]"
            >
              <Icon :name="expandedCharts[entry.job.id] ? 'chevron_up' : 'chevron_down'" :size="13" />
              <span>
                {{
                  expandedCharts[entry.job.id]
                    ? mt('coreMetrics')
                    : `${mt('allMetrics')} (${entry.train.series.length})`
                }}
              </span>
            </button>
          </div>
          <div class="charts-grid">
            <MetricChart
              v-for="series in expandedCharts[entry.job.id]
                ? entry.train.series
                : entry.train.series.slice(0, 2)"
              :key="series.key"
              :points="series.points"
              :label="series.label"
              :linked="store.chartLinked"
              :hover-x="hoverEpochs[entry.job.id] ?? null"
              @update:hover-x="hoverEpochs[entry.job.id] = $event"
            />
          </div>
        </div>

        <CvEffectPreviewStrip
          v-if="entry.runId"
          kind="training"
          :target-id="entry.runId"
          :refresh-key="`${entry.train.bestEpoch ?? 0}:${entry.job.state}`"
        />
      </template>

      <!-- 2. Independent Evaluation Job Card -->
      <template v-else-if="entry.op === 'evaluate'">
        <header class="monitor-head">
          <span class="state-dot" :class="entry.job.state" />
          <strong class="monitor-title">{{ entry.job.title }}</strong>
          <template v-if="entry.evaluation">
            <span class="meta-chip">
              {{ entry.evaluation.testImages }} {{ mt('images') }}
              <template v-if="entry.evaluation.testGroups">
                · {{ entry.evaluation.testGroups }} {{ mt('groups') }}
              </template>
            </span>
            <span
              v-if="entry.evaluation.parityPassed !== null"
              class="status-tag"
              :class="entry.evaluation.parityPassed ? 'passed' : 'warning'"
            >
              {{ mt(entry.evaluation.parityPassed ? 'parityPassed' : 'parityFailed') }}
            </span>
          </template>
          <span class="spacer" />
          <span v-if="entry.job.state !== 'succeeded'" class="status-tag" :class="entry.job.state">
            {{ stateLabel(entry.job) }}
          </span>
          <button
            v-if="entry.job.state === 'queued' || entry.job.state === 'running'"
            type="button"
            class="button small"
            @click="workbench.perform(() => store.cancelJob(entry.job.id))"
          >
            {{ mt('cancel') }}
          </button>
          <button
            type="button"
            class="agent-icon-button small"
            :aria-label="mt('openEvaluationTab')"
            :title="mt('openEvaluationTab')"
            @click="openWorkspaceTab('evaluation')"
          >
            <Icon name="open" :size="14" />
          </button>
        </header>

        <div
          v-if="entry.job.state === 'queued' || entry.job.state === 'running'"
          class="progress-block"
          role="status"
        >
          <div class="progress-track" :aria-label="entry.job.title">
            <div
              class="progress-fill live"
              :style="{
                width: `${Math.max(2, Math.min(100, Math.round(entry.job.progress * 100)))}%`,
              }"
            />
          </div>
          <div class="progress-meta">
            <span>
              {{ entry.job.message }} ·
              {{ Math.round(Math.min(1, Math.max(0, entry.job.progress)) * 100) }}%
            </span>
            <span class="spacer" />
            <span v-if="jobElapsed(entry.job)">{{ mt('elapsed') }} {{ jobElapsed(entry.job) }}</span>
          </div>
        </div>

        <template v-if="entry.evaluation">
          <div v-if="entry.evaluation.kpis.length" class="kpi-grid" data-testid="cv-eval-kpis">
            <div
              v-for="kpi in entry.evaluation.kpis"
              :key="kpi.key"
              class="kpi-box"
              :class="{ primary: kpi.primary }"
            >
              <div class="kpi-top">
                <span class="kpi-label">{{ kpi.label }}</span>
              </div>
              <strong class="kpi-value">{{ kpi.value }}</strong>
              <span v-if="kpi.sub" class="kpi-sub">{{ kpi.sub }}</span>
            </div>
          </div>
          <CvEffectPreviewStrip
            v-if="entry.evalId"
            kind="evaluation"
            :target-id="entry.evalId"
            :refresh-key="entry.job.state"
          />
        </template>
      </template>

      <!-- 3. Other Active Workshop Jobs -->
      <template v-else>
        <header class="monitor-head">
          <span class="state-dot" :class="entry.job.state" />
          <strong class="monitor-title">{{ entry.job.title }}</strong>
          <span class="spacer" />
          <span class="status-tag" :class="entry.job.state">{{ stateLabel(entry.job) }}</span>
          <button
            v-if="entry.job.state === 'queued' || entry.job.state === 'running'"
            type="button"
            class="button small"
            @click="workbench.perform(() => store.cancelJob(entry.job.id))"
          >
            {{ mt('cancel') }}
          </button>
        </header>
        <div class="progress-block" role="status">
          <div class="progress-track" :aria-label="entry.job.title">
            <div
              class="progress-fill"
              :class="{ live: entry.job.state === 'running' }"
              :style="{
                width: `${Math.max(2, Math.min(100, Math.round(entry.job.progress * 100)))}%`,
              }"
            />
          </div>
          <div class="progress-meta">
            <span>
              {{ entry.job.message }} ·
              {{ Math.round(Math.min(1, Math.max(0, entry.job.progress)) * 100) }}%
            </span>
            <span class="spacer" />
            <span v-if="jobElapsed(entry.job)">{{ mt('elapsed') }} {{ jobElapsed(entry.job) }}</span>
          </div>
        </div>
      </template>
    </section>
  </div>
</template>

<style scoped>
.cv-turn-monitors {
  display: grid;
  gap: 10px;
}
.cv-monitor-card {
  display: grid;
  gap: 11px;
  padding: 12px 14px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
}
.cv-monitor-card.running {
  border-color: color-mix(in srgb, var(--yz-accent) 32%, var(--yz-border));
}
.monitor-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  min-width: 0;
}
.monitor-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--yz-text);
}
.spacer {
  flex: 1;
}
.state-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: none;
  background: var(--yz-faint);
}
.state-dot.queued {
  background: var(--yz-info);
}
.state-dot.running {
  background: var(--yz-warning);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--yz-warning) 20%, transparent);
  animation: dot-pulse 1.6s ease-in-out infinite;
}
.state-dot.succeeded {
  background: var(--yz-accent);
}
.state-dot.failed {
  background: var(--yz-danger);
}
@keyframes dot-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.45;
  }
}
.meta-chip {
  padding: 1px 7px;
  border-radius: var(--yz-radius-sm);
  background: var(--yz-subtle);
  border: 1px solid color-mix(in srgb, var(--yz-border) 75%, transparent);
  color: var(--yz-muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.status-tag.passed,
.status-tag.succeeded {
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.status-tag.running {
  background: var(--yz-info-soft);
  color: var(--yz-info);
}
.status-tag.warning,
.status-tag.cancelled {
  background: var(--yz-warning-soft);
  color: var(--yz-warning);
}
.status-tag.failed {
  background: var(--yz-danger-soft);
  color: var(--yz-danger);
}
.progress-block {
  display: grid;
  gap: 5px;
}
.progress-track {
  height: 6px;
  border-radius: 999px;
  background: var(--yz-subtle);
  overflow: hidden;
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--yz-border) 70%, transparent);
}
.progress-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--yz-accent);
  transition: width 320ms var(--yz-ease);
}
.progress-fill.live {
  background: linear-gradient(
    90deg,
    var(--yz-accent) 0%,
    color-mix(in srgb, var(--yz-accent) 68%, #ffffff) 50%,
    var(--yz-accent) 100%
  );
  background-size: 200% 100%;
  animation: bar-flow 1.8s linear infinite;
}
@keyframes bar-flow {
  0% {
    background-position: 100% 0;
  }
  100% {
    background-position: -100% 0;
  }
}
.progress-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--yz-muted);
  font-variant-numeric: tabular-nums;
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(126px, 1fr));
  gap: 8px;
}
.kpi-box {
  display: grid;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.kpi-box.primary {
  background: color-mix(in srgb, var(--yz-accent-soft) 45%, var(--yz-panel));
  border-color: color-mix(in srgb, var(--yz-accent) 32%, var(--yz-border));
}
.kpi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
}
.kpi-label {
  font-size: 11px;
  color: var(--yz-muted);
}
.kpi-delta {
  padding: 0 5px;
  border-radius: var(--yz-radius-sm);
  font-size: 10.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  background: var(--yz-hover);
  color: var(--yz-muted);
}
.kpi-delta.up {
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.kpi-delta.down {
  background: var(--yz-warning-soft);
  color: var(--yz-warning);
}
.kpi-value {
  font-size: 17px;
  font-weight: 600;
  color: var(--yz-text);
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.015em;
}
.kpi-sub {
  font-size: 11px;
  color: var(--yz-faint);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.charts-block {
  display: grid;
  gap: 6px;
}
.charts-head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.charts-title {
  font-size: var(--yz-fs-xs);
  font-weight: 600;
  color: var(--yz-muted);
}
.link-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
  color: var(--yz-muted);
  font: inherit;
  font-size: 11px;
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
.charts-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 8px;
}
.charts-grid :deep(.metric-chart) {
  padding: 8px 10px 6px;
}
.charts-grid :deep(.metric-chart figcaption) {
  font-size: 11.5px;
}
.charts-foot {
  display: flex;
  justify-content: flex-end;
}
.link-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border: 0;
  border-radius: var(--yz-radius-sm);
  background: transparent;
  color: var(--yz-muted);
  font: inherit;
  font-size: 11.5px;
  cursor: pointer;
}
.link-toggle:hover {
  background: var(--yz-hover);
  color: var(--yz-text);
}
</style>
