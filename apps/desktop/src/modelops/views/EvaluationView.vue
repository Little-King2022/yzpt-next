<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Icon from '../../app/Icon.vue'
import { useModelops, type CvRecord } from '../../stores/modelops'
import { formatNumber, mt } from '../zh-CN'
import { headlineMetric } from '../metrics'

const store = useModelops()
const detail = computed(() => store.detail)
const evaluations = computed(() => [...(detail.value?.evaluations ?? [])].reverse())
const selected = ref('')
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
const headline = (record: CvRecord) => {
  return headlineMetric(values(record, 'metrics'))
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
    <div v-if="!evaluations.length" class="empty">
      <Icon name="checkmark_circle" :size="26" />
      <span>{{ mt('noEvaluations') }}</span>
    </div>
    <template v-else>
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
            <td>
              <span class="status-tag" :class="(record.data.parity as Record<string, unknown>)?.passed ? 'passed' : 'warning'">
                {{ mt((record.data.parity as Record<string, unknown>)?.passed ? 'parityPassed' : 'parityFailed') }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>
      <template v-if="current">
        <dl class="evaluation-facts">
          <div><dt>{{ mt('evaluationBoundary') }}</dt><dd>{{ current.data.test_images }} {{ mt('images') }} · {{ current.data.test_groups ?? '—' }} {{ mt('groups') }}</dd></div>
          <div><dt>{{ mt('evaluatedAt') }}</dt><dd>{{ current.created_at.slice(0, 19).replace('T', ' ') }}</dd></div>
          <div><dt>{{ mt('onnxParity') }}</dt><dd><span class="status-tag" :class="parity.passed ? 'passed' : 'warning'">{{ mt(parity.passed ? 'parityPassed' : 'parityFailed') }}</span></dd></div>
          <div><dt>conf / IoU</dt><dd>{{ current.data.conf ?? '—' }} / {{ current.data.iou ?? '—' }}</dd></div>
        </dl>
        <div class="metric-grid">
          <div v-for="row in metricRows" :key="row.key" class="metric">
            <span class="label">{{ row.label }}</span>
            <strong>{{ formatNumber(row.torch) }}</strong>
            <span class="sub">ONNX {{ formatNumber(row.onnx) }}</span>
          </div>
          <template v-if="counts.n">
            <div class="metric"><span class="label">{{ mt('countMae') }}</span><strong>{{ formatNumber(counts.mae, 2) }}</strong><span class="sub">n {{ counts.n }}</span></div>
            <div class="metric"><span class="label">{{ mt('countRmse') }}</span><strong>{{ formatNumber(counts.rmse, 2) }}</strong></div>
            <div class="metric"><span class="label">{{ mt('countBias') }}</span><strong>{{ formatNumber(counts.bias, 2) }}</strong></div>
            <div class="metric"><span class="label">{{ mt('countR2') }}</span><strong>{{ formatNumber(counts.r2, 3) }}</strong></div>
          </template>
          <template v-if="coverage.n">
            <div class="metric"><span class="label">{{ mt('coverageMae') }}</span><strong>{{ formatNumber(coverage.mae, 2) }}</strong><span class="sub">% · n {{ coverage.n }}</span></div>
            <div class="metric"><span class="label">{{ mt('coverageRmse') }}</span><strong>{{ formatNumber(coverage.rmse, 2) }}</strong><span class="sub">%</span></div>
            <div class="metric"><span class="label">{{ mt('coverageBias') }}</span><strong>{{ formatNumber(coverage.bias, 2) }}</strong><span class="sub">%</span></div>
            <div class="metric"><span class="label">{{ mt('coverageR2') }}</span><strong>{{ formatNumber(coverage.r2, 3) }}</strong></div>
          </template>
        </div>
        <dl class="parity">
          <template v-for="(value, key) in parity" :key="key">
            <dt>{{ key }}</dt>
            <dd>{{ typeof value === 'number' ? formatNumber(value, 4) : String(value) }}</dd>
          </template>
        </dl>
        <template v-if="perClass.length > 1">
          <h3>{{ mt('classes') }}</h3>
          <table class="cv-table">
            <tbody>
              <tr v-for="[name, value] in perClass" :key="name">
                <td>{{ name }}</td>
                <td class="num">{{ formatNumber(value) }}</td>
              </tr>
            </tbody>
          </table>
        </template>
        <template v-if="failures.length">
          <h3>{{ mt('failures') }}</h3>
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
        </template>
      </template>
    </template>
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(130px, 1fr));
  gap: 8px;
}
.evaluation-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 8px; margin: 0; }
.evaluation-facts div { display: grid; gap: 3px; padding: 9px 10px; border: 1px solid var(--yz-border); border-radius: var(--yz-radius); }
.evaluation-facts dt { color: var(--yz-muted); font-size: var(--yz-fs-xs); }.evaluation-facts dd { margin: 0; font-size: var(--yz-fs-sm); }
.metric {
  display: grid;
  gap: 2px;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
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
</style>
