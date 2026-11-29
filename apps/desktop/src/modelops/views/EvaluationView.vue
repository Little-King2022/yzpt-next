<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { useModelops, type CvRecord } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import RegisterDialog from '../dialogs/RegisterDialog.vue'
import { formatNumber, mt } from '../zh-CN'
import { headlineMetric, headlineMetricKey, headlineTrainingMetric } from '../metrics'

const store = useModelops(),
  workbench = useWorkbench()
const detail = computed(() => store.detail)
const candidates = computed(() => [...(detail.value?.candidates ?? [])].reverse())
const evaluations = computed(() => [...(detail.value?.evaluations ?? [])].reverse())
const selected = ref('')
const registering = ref<CvRecord | null>(null)
const runtimeReady = computed(() => store.runtime?.state === 'installed')
const metricTitle = computed(() => mt(headlineMetricKey(detail.value?.task.task_type)))

watch(
  evaluations,
  (value) => {
    if (!value.some((item) => item.id === selected.value)) selected.value = value[0]?.id ?? ''
  },
  { immediate: true },
)
const current = computed(() => evaluations.value.find((item) => item.id === selected.value))
type Values = Record<string, number | null | undefined>
const values = (record: CvRecord | undefined, key: string) => (record?.data[key] ?? {}) as Values
const parity = computed(() => values(current.value, 'parity') as Record<string, unknown>)
const candidateName = (record: CvRecord) =>
  detail.value?.candidates.find((item) => item.id === record.data.candidate_id)?.name ?? '—'
const headline = (record: CvRecord) => headlineMetric(values(record, 'metrics'))
const valMetric = (candidate: CvRecord) =>
  headlineTrainingMetric(candidate.data.val_metrics as Record<string, number> | undefined)
const passed = (candidate: CvRecord) => {
  const evaluation = detail.value?.evaluations.find(
    (item) => item.id === candidate.data.latest_evaluation_id,
  )
  return Boolean((evaluation?.data.parity as Record<string, unknown> | undefined)?.passed)
}
const evaluating = (candidate: CvRecord) =>
  store.jobs.some(
    (job) =>
      ['queued', 'running'].includes(job.state) &&
      ((job.params as Record<string, unknown>)?.candidate as Record<string, unknown> | undefined)
        ?.id === candidate.id,
  )
async function evaluate(candidate: CvRecord) {
  const job = await workbench.perform(() => store.evaluate(candidate.id))
  if (job) ElMessage.success(mt('evaluationSubmitted'))
}
function pickCandidate(candidate: CvRecord) {
  const latestId = String(candidate.data.latest_evaluation_id ?? '')
  if (latestId && evaluations.value.some((item) => item.id === latestId)) selected.value = latestId
}

const metricRows = computed(() => {
  const metrics = values(current.value, 'metrics')
  const onnx = values(current.value, 'onnx_metrics')
  const labels: Record<string, string> = {
    map50: mt('map50'),
    map50_95: mt('map50_95'),
    precision: mt('precision'),
    recall: mt('recall'),
    mask_map50: mt('maskMap50'),
    miou: mt('miou'),
    foreground_iou: mt('foregroundIou'),
    dice: mt('dice'),
    pixel_accuracy: mt('pixelAccuracy'),
    top1: mt('top1'),
  }
  return Object.keys(labels)
    .filter((key) => typeof metrics[key] === 'number')
    .map((key) => ({ key, label: labels[key], torch: metrics[key], onnx: onnx[key] }))
})
const counts = computed(() => values(current.value, 'counts'))
const coverage = computed(() => values(current.value, 'coverage'))
const failures = computed(
  () =>
    (current.value?.data.failures ?? []) as {
      image_id: string
      truth: number
      predicted: number
      iou?: number
    }[],
)
const failureIou = computed(() => failures.value.some((row) => typeof row.iou === 'number'))
const perClass = computed(() => Object.entries(values(current.value, 'per_class')))
</script>

<template>
  <div v-if="detail" class="cv-view">
    <template v-if="!candidates.length">
      <div class="empty">
        <Icon name="checkmark_circle" :size="26" />
        <span>{{ mt('noCandidates') }}</span>
        <button type="button" class="button primary small" @click="store.openView('training')">
          {{ mt('goToTraining') }}
        </button>
      </div>
    </template>
    <template v-else>
      <h3>{{ mt('candidates') }}</h3>
      <div class="scroll-table">
        <table class="cv-table">
          <thead>
            <tr>
              <th>{{ mt('candidate') }}</th>
              <th class="num">{{ mt('val') }} {{ metricTitle }}</th>
              <th class="num">{{ mt('epochs') }}</th>
              <th>{{ mt('evaluation') }}</th>
              <th class="num">{{ mt('modelSizeBytes') }}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="candidate in candidates"
              :key="candidate.id"
              class="clickable"
              :class="{ selected: candidate.data.latest_evaluation_id === selected }"
              @click="pickCandidate(candidate)"
            >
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
                  @click.stop="evaluate(candidate)"
                >
                  {{ mt('evaluate') }}
                </button>
                <button
                  v-if="candidate.data.registered_model_id"
                  type="button"
                  class="button small"
                  @click.stop="store.openModels()"
                >
                  {{ mt('openModelLibrary') }}
                </button>
                <button
                  v-else
                  type="button"
                  class="button small primary"
                  :disabled="!passed(candidate)"
                  @click.stop="registering = candidate"
                >
                  {{ mt('registerModel') }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="!evaluations.length" class="empty small">
        <span>{{ mt('noEvaluations') }}</span>
        <button
          type="button"
          class="button primary small"
          :disabled="!runtimeReady || evaluating(candidates[0])"
          @click="evaluate(candidates[0])"
        >
          {{ mt('evaluate') }}
        </button>
      </div>
      <template v-else>
        <div v-if="evaluations.length > 1" class="eval-history">
          <h3>{{ mt('evaluation') }}</h3>
          <div class="scroll-table">
            <table class="cv-table">
              <thead>
                <tr>
                  <th>{{ mt('candidate') }}</th>
                  <th class="num">{{ mt('testImages') }}</th>
                  <th class="num">{{ mt('testGroups') }}</th>
                  <th class="num">{{ mt('headlineMetric') }}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="record in evaluations"
                  :key="record.id"
                  class="clickable"
                  :class="{ selected: record.id === selected }"
                  @click="selected = record.id"
                >
                  <td>{{ candidateName(record) }}</td>
                  <td class="num">{{ record.data.test_images }}</td>
                  <td class="num">{{ record.data.test_groups ?? '—' }}</td>
                  <td class="num">{{ formatNumber(headline(record)) }}</td>
                  <td class="actions">
                    <span
                      class="status-tag"
                      :class="(record.data.parity as Record<string, unknown>)?.passed ? 'passed' : 'warning'"
                    >
                      {{
                        mt(
                          (record.data.parity as Record<string, unknown>)?.passed
                            ? 'parityPassed'
                            : 'parityFailed',
                        )
                      }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <h3 v-else>{{ mt('evaluation') }}</h3>
        <template v-if="current">
          <dl class="evaluation-facts">
            <div>
              <dt>{{ mt('evaluationBoundary') }}</dt>
              <dd>
                {{ current.data.test_images }} {{ mt('images') }} ·
                {{ current.data.test_groups ?? '—' }} {{ mt('groups') }}
              </dd>
            </div>
            <div>
              <dt>{{ mt('evaluatedAt') }}</dt>
              <dd>{{ current.created_at.slice(0, 19).replace('T', ' ') }}</dd>
            </div>
            <div>
              <dt>{{ mt('onnxParity') }}</dt>
              <dd>
                <span class="status-tag" :class="parity.passed ? 'passed' : 'warning'">{{
                  mt(parity.passed ? 'parityPassed' : 'parityFailed')
                }}</span>
              </dd>
            </div>
            <div>
              <dt>conf / IoU</dt>
              <dd>{{ current.data.conf ?? '—' }} / {{ current.data.iou ?? '—' }}</dd>
            </div>
          </dl>
          <div class="metric-grid">
            <div
              v-for="(row, index) in metricRows"
              :key="row.key"
              class="metric"
              :class="{ primary: index === 0 }"
            >
              <span class="label">{{ row.label }}</span>
              <strong>{{ formatNumber(row.torch) }}</strong>
              <span class="sub">ONNX {{ formatNumber(row.onnx) }}</span>
            </div>
            <template v-if="counts.n">
              <div class="metric">
                <span class="label">{{ mt('countMae') }}</span>
                <strong>{{ formatNumber(counts.mae, 2) }}</strong>
                <span class="sub">n {{ counts.n }}</span>
              </div>
              <div class="metric">
                <span class="label">{{ mt('countRmse') }}</span>
                <strong>{{ formatNumber(counts.rmse, 2) }}</strong>
              </div>
              <div class="metric">
                <span class="label">{{ mt('countBias') }}</span>
                <strong>{{ formatNumber(counts.bias, 2) }}</strong>
              </div>
              <div class="metric">
                <span class="label">{{ mt('countR2') }}</span>
                <strong>{{ formatNumber(counts.r2, 3) }}</strong>
              </div>
            </template>
            <template v-if="coverage.n">
              <div class="metric">
                <span class="label">{{ mt('coverageMae') }}</span>
                <strong>{{ formatNumber(coverage.mae, 2) }}</strong>
                <span class="sub">% · n {{ coverage.n }}</span>
              </div>
              <div class="metric">
                <span class="label">{{ mt('coverageRmse') }}</span>
                <strong>{{ formatNumber(coverage.rmse, 2) }}</strong>
                <span class="sub">%</span>
              </div>
              <div class="metric">
                <span class="label">{{ mt('coverageBias') }}</span>
                <strong>{{ formatNumber(coverage.bias, 2) }}</strong>
                <span class="sub">%</span>
              </div>
              <div class="metric">
                <span class="label">{{ mt('coverageR2') }}</span>
                <strong>{{ formatNumber(coverage.r2, 3) }}</strong>
              </div>
            </template>
          </div>
          <details class="parity-details">
            <summary>{{ mt('technicalDetails') }}</summary>
            <dl class="parity">
              <template v-for="(value, key) in parity" :key="key">
                <dt>{{ key }}</dt>
                <dd>{{ typeof value === 'number' ? formatNumber(value, 4) : String(value) }}</dd>
              </template>
            </dl>
          </details>
          <template v-if="perClass.length > 1">
            <h3>{{ mt('classes') }}</h3>
            <div class="scroll-table">
              <table class="cv-table">
                <tbody>
                  <tr v-for="[name, value] in perClass" :key="name">
                    <td>{{ name }}</td>
                    <td class="num">{{ formatNumber(value) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
          <template v-if="failures.length">
            <h3>{{ mt('failures') }}</h3>
            <div class="scroll-table">
              <table class="cv-table">
                <thead>
                  <tr>
                    <th>{{ mt('images') }}</th>
                    <th class="num">{{ mt('truth') }}</th>
                    <th class="num">{{ mt('predicted') }}</th>
                    <th v-if="failureIou" class="num">{{ mt('iou') }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in failures" :key="row.image_id">
                    <td class="mono">{{ row.image_id }}</td>
                    <td class="num">{{ row.truth }}</td>
                    <td class="num">{{ row.predicted }}</td>
                    <td v-if="failureIou" class="num">{{ formatNumber(row.iou, 3) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </template>
      </template>
    </template>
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
.eval-history {
  display: grid;
  gap: 8px;
}
.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(136px, 1fr));
  gap: 8px;
}
.evaluation-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
}
@container (min-width: 680px) {
  .evaluation-facts {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
.evaluation-facts div {
  display: grid;
  gap: 3px;
  padding: 9px 11px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
}
.evaluation-facts dt {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.evaluation-facts dd {
  margin: 0;
  font-size: var(--yz-fs-sm);
  font-weight: 500;
}
.metric {
  display: grid;
  gap: 2px;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
}
.metric.primary {
  border-color: color-mix(in srgb, var(--yz-accent) 40%, var(--yz-border));
  background: color-mix(in srgb, var(--yz-accent-soft) 45%, var(--yz-panel));
}
.metric.primary strong {
  color: var(--yz-accent);
  font-size: 21px;
}
.metric .label,
.metric .sub {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.metric strong {
  font-size: var(--yz-fs-lg);
  font-variant-numeric: tabular-nums;
}
.parity-details {
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.parity-details summary {
  cursor: pointer;
  margin-bottom: 6px;
}
.parity {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 4px 14px;
  margin: 0;
  font-size: var(--yz-fs-xs);
}
.parity dt {
  color: var(--yz-muted);
  font-family: var(--yz-mono);
}
.parity dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}
.empty.small {
  padding: 16px 0;
}
</style>
