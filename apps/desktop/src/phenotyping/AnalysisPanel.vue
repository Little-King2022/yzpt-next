<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import Icon from '../app/Icon.vue'
import YSelect from '../ui/YSelect.vue'
import YNumber from '../ui/YNumber.vue'
import { useWorkbench } from '../stores/workbench'
import { usePhenotyping, traitKey, type Analysis, type AnalysisRequest } from './data'
import { usePhenotypeView } from './state'
import { numberLabel, pt } from './zh-CN'
import { downloadCsv, downloadChartPng } from './export'
import { fullTime } from '../agentic/time'
import CorrelationChart from './CorrelationChart.vue'
import ScatterChart from './ScatterChart.vue'
import TrendChart from './TrendChart.vue'
import DistributionChart from './DistributionChart.vue'
import { useAgentic } from '../agentic/workspace'
import { useWorkbenchMode } from '../stores/mode'
import { openEntityPage } from '../app/classicNavigation'
import { t } from '../app/i18n'
import { api, unwrap } from '../api/client'
import { useWorkflowRecords } from './workflow-ui'
import { wf } from './workflow-i18n'

const workbench = useWorkbench(),
  data = usePhenotyping(),
  view = usePhenotypeView()
const kind = ref<AnalysisRequest['kind']>('correlation')
const selectedObservations = ref<string[]>([]),
  selectedTraits = ref<string[]>([]),
  predictors = ref<string[]>([])
const target = ref(''),
  method = ref('pearson'),
  groupBy = ref('variety'),
  alpha = ref(1),
  bins = ref(5)
const ranges = reactive<Record<string, { min: string; max: string }>>({})
const busy = ref(false),
  reporting = ref(false),
  reportTitle = ref(pt('reportName')),
  reportIds = ref<string[]>([])
const pendingJob = ref(''),
  selectedBeforeSubmit = ref('')
const formOpen = ref(true),
  chartCard = ref<HTMLElement>()
const screenPage = ref(0)
const screenPageSize = 75
const { context: workflowContext, history: workflowHistory } = useWorkflowRecords()
const resultSetId = ref('')
const readiness = ref<{ signature: string; token: string; count: number; usable: number }>()
watch(workflowContext, () => { resultSetId.value = ''; readiness.value = undefined })
const types: { value: AnalysisRequest['kind']; label: string; icon: string }[] = [
  { value: 'correlation', label: pt('correlation'), icon: 'grid' },
  { value: 'regression', label: pt('regression'), icon: 'data_area' },
  { value: 'trend', label: pt('trend'), icon: 'plant_grass' },
  { value: 'distribution', label: pt('distribution'), icon: 'map' },
  { value: 'screen', label: pt('screen'), icon: 'target' },
  { value: 'geodetector', label: pt('geodetector'), icon: 'grid_dots' },
]
const typeLabel = (value: string) => types.find((item) => item.value === value)?.label || value
const observedMeasurements = computed(() =>
  data.measurements.filter((row) => selectedObservations.value.includes(row.observation_id)),
)
const traits = computed(() => {
  const available = new Map<string, Set<string>>()
  for (const row of observedMeasurements.value) {
    const key = traitKey(row)
    if (!available.has(key)) available.set(key, new Set())
    available.get(key)!.add(row.observation_id)
  }
  return data.traitOptions.filter((option) => selectedObservations.value.every(
    (id) => available.get(option.value)?.has(id),
  ))
})
const selectedResult = computed(
  () => view.reportId ? undefined : view.analysisId
    ? data.analyses.find((analysis) => analysis.id === view.analysisId)
    : data.relevantAnalyses.filter((analysis) => analysis.kind === kind.value).at(-1),
)
const result = computed(() => selectedResult.value?.result)
const resultLabels = computed(() => ({ ...data.labels, ...result.value?.trait_labels }))
const legacyObservations = ref<NonNullable<Analysis['observations']>>([])
watch(selectedResult, (analysis, _, cleanup) => {
  legacyObservations.value = []
  if (!analysis || analysis.observations?.length) return
  let active = true
  cleanup(() => { active = false })
  void workbench.perform(async () => {
    const response = await api().GET('/api/v1/analysis/{analysis_id}', {
      params: { path: { analysis_id: analysis.id } },
    })
    if (active && selectedResult.value?.id === analysis.id)
      legacyObservations.value = unwrap(response).observations || []
  })
}, { immediate: true })
const historicalNames = computed(() => Object.fromEntries(
  (selectedResult.value?.observations?.length
    ? selectedResult.value.observations
    : legacyObservations.value).map((item) => [item.id, item.name]),
))
const frozenScope = computed(() => selectedResult.value?.request.observation_ids
  .map((id) => historicalNames.value[id] || id.slice(0, 8)).join(' · '))
const scopedReports = computed(() => view.reportId
  ? data.reports.filter((report) => report.id === view.reportId)
  : [...data.relevantReports].reverse())
const visibleScreenRows = computed(() => (result.value?.selected || []).slice(
  screenPage.value * screenPageSize, (screenPage.value + 1) * screenPageSize,
))
const formScope = computed(() => data.observations
  .filter((item) => selectedObservations.value.includes(item.id)).map((item) => item.name).join(' · '))
const historyOptions = computed(() => {
  const records = [...data.relevantAnalyses]
  if (selectedResult.value && !records.some((item) => item.id === selectedResult.value?.id))
    records.push(selectedResult.value)
  return records
    .map((analysis) => ({
      value: analysis.id,
      label: `${analysis.title || typeLabel(analysis.kind)} · ${fullTime(analysis.created_at)}`,
    }))
    .reverse()
})
const groupOptions = computed(() => {
  const keys = new Set<string>(['variety'])
  for (const measurement of observedMeasurements.value)
    for (const key of Object.keys(measurement.plot_properties || {}))
      if (!['plot_code', 'id', 'observation_id'].includes(key)) keys.add(key)
  return [...keys].map((key) => ({
    value: key,
    label: key === 'variety' ? pt('variety') : key === 'field_id' ? pt('field') : key,
  }))
})
const methodOptions = computed(() =>
  kind.value === 'regression'
    ? [
        { value: 'linear', label: pt('linear') },
        { value: 'ridge', label: pt('ridge') },
      ]
    : [
        { value: 'pearson', label: pt('pearson') },
        { value: 'spearman', label: pt('spearman') },
      ],
)
const filters = computed(() =>
  selectedTraits.value.flatMap((trait) => {
    const range = ranges[trait]
    if (!range || (!range.min.trim() && !range.max.trim())) return []
    return [
      {
        trait,
        minimum: range.min.trim() ? Number(range.min) : undefined,
        maximum: range.max.trim() ? Number(range.max) : undefined,
      },
    ]
  }),
)
const canAnalyze = computed(() => {
  if (busy.value || !selectedObservations.value.length || !observedMeasurements.value.length)
    return false
  if (kind.value === 'correlation') return selectedTraits.value.length >= 2
  if (['trend', 'distribution'].includes(kind.value)) return selectedTraits.value.length === 1
  if (['regression', 'geodetector'].includes(kind.value))
    return !!target.value && predictors.value.length > 0 && !predictors.value.includes(target.value)
  if (kind.value === 'screen')
    return (
      filters.value.length > 0 &&
      filters.value.every(
        (filter) =>
          (filter.minimum === undefined || Number.isFinite(filter.minimum)) &&
          (filter.maximum === undefined || Number.isFinite(filter.maximum)) &&
          (filter.minimum === undefined ||
            filter.maximum === undefined ||
            filter.minimum <= filter.maximum),
      )
    )
  return false
})
watch(
  selectedResult,
  (analysis) => {
    screenPage.value = 0
    if (analysis && types.some((type) => type.value === analysis.kind))
      kind.value = analysis.kind as AnalysisRequest['kind']
    formOpen.value = !analysis
  },
  { immediate: true },
)
watch(
  () => `${workbench.workspace.path}:${workbench.experimentId}`,
  (_, previous) => {
    selectedObservations.value = workbench.observationId
      ? [workbench.observationId]
      : data.observations.map((observation) => observation.id)
    reportIds.value = []
    if (previous !== undefined) {
      view.analysisId = ''
      view.reportId = ''
    }
  },
  { immediate: true, flush: 'sync' },
)
watch(
  traits,
  (options) => {
    const ids = new Set(options.map((option) => option.value))
    selectedTraits.value = selectedTraits.value.filter((trait) => ids.has(trait))
    if (!selectedTraits.value.length)
      selectedTraits.value = options
        .slice(0, kind.value === 'correlation' ? 2 : 1)
        .map((option) => option.value)
    if (!ids.has(target.value)) target.value = options[0]?.value || ''
    predictors.value = predictors.value.filter((trait) => ids.has(trait) && trait !== target.value)
    for (const option of options) ranges[option.value] ||= { min: '', max: '' }
  },
  { immediate: true },
)
watch(kind, (value) => {
  method.value = value === 'regression' ? 'linear' : 'pearson'
  if (['trend', 'distribution'].includes(value))
    selectedTraits.value = selectedTraits.value.slice(0, 1)
})
function chooseKind(value: AnalysisRequest['kind']) {
  kind.value = value
  view.reportId = ''
  view.analysisId =
    data.relevantAnalyses.filter((analysis) => analysis.kind === value).at(-1)?.id || ''
}
watch(target, (value) => {
  predictors.value = predictors.value.filter((trait) => trait !== value)
})
watch(
  () => data.revision,
  () => {
    if (!pendingJob.value) return
    const analysis = data.relevantAnalyses.find((item) => item.job_id === pendingJob.value)
    if (analysis) {
      if (view.analysisId === selectedBeforeSubmit.value) view.analysisId = analysis.id
      pendingJob.value = ''
    }
  },
)
function toggleTrait(value: string, predictive = false) {
  const model = predictive ? predictors : selectedTraits
  if (!predictive && ['trend', 'distribution'].includes(kind.value)) {
    model.value = [value]
    return
  }
  model.value = model.value.includes(value)
    ? model.value.filter((item) => item !== value)
    : [...model.value, value]
}
function toggleObservation(value: string) {
  selectedObservations.value = selectedObservations.value.includes(value)
    ? selectedObservations.value.filter((item) => item !== value)
    : [...selectedObservations.value, value]
}
function analysisBody(): AnalysisRequest {
  return {
    kind: kind.value,
    observation_ids: [...selectedObservations.value],
    traits: [...selectedTraits.value],
    target: target.value || undefined,
    predictors: [...predictors.value],
    method: method.value as AnalysisRequest['method'],
    group_by: groupBy.value,
    filters: kind.value === 'screen' ? filters.value : [],
    ridge_alpha: alpha.value,
    strata_bins: bins.value,
    result_set_id: resultSetId.value || null,
    title: '',
  }
}
const analysisSignature = computed(() => JSON.stringify([workflowContext.value, analysisBody()]))
async function analyze(previewOnly = false) {
  if (!canAnalyze.value) return
  busy.value = true
  try {
    await workbench.perform(async () => {
      const body = analysisBody()
      const signature = analysisSignature.value
      if (previewOnly || readiness.value?.signature !== signature) {
        const result = unwrap(await api().POST('/api/v1/workflow/analysis/preflight', { body }))
        if (signature !== analysisSignature.value) return
        readiness.value = { signature, token: String(result.token), count: Number(result.measurement_count),
          usable: Number(result.usable) }
      }
      if (previewOnly || signature !== analysisSignature.value || !readiness.value) return
      selectedBeforeSubmit.value = view.analysisId
      pendingJob.value = (await data.analyze({ ...body, preflight_token: readiness.value.token })).id
    })
  } finally {
    busy.value = false
  }
}
async function generateReport() {
  const ids = reportIds.value.length
    ? reportIds.value
    : selectedResult.value
      ? [selectedResult.value.id]
      : []
  if (!ids.length || !reportTitle.value.trim()) return
  reporting.value = true
  try {
    await workbench.perform(() => data.report(ids, reportTitle.value.trim()))
  } finally {
    reporting.value = false
  }
}
async function locate(plotId: string, observationId: string) {
  await openEntityPage('plot', plotId, () => {
    if (workbench.observationId === observationId) showMap()
  })
}
function showMap() {
  if (useWorkbenchMode().mode === 'agentic') useAgentic().showDocument('map')
  else workbench.openDocument('map')
}
async function classifyMap() {
  const analysis = selectedResult.value
  if (!analysis) return
  const observationId = analysis.request.observation_ids.includes(workbench.observationId)
    ? workbench.observationId
    : analysis.request.observation_ids[0]
  if (!(await workbench.switchObservation(observationId))) return
  view.thematic = null
  workbench.vectorStyle.mode = 'categorized'
  workbench.vectorStyle.field = analysis.request.group_by || 'variety'
  showMap()
  await nextTick()
  workbench.mapAction('fitPlots', 'all')
}
async function showFile(file: string) {
  if (workbench.workspace.path && file)
    await window.yzpt.shell.showResult(workbench.workspace.path, file)
}
async function exportPng() {
  const svg = chartCard.value?.querySelector('svg.ph-chart')
  if (!(svg instanceof SVGSVGElement) || !selectedResult.value) return
  try {
    await downloadChartPng(
      svg,
      `${selectedResult.value.kind}-${selectedResult.value.id.slice(0, 8)}.png`,
    )
  } catch (error) {
    throw new Error(pt('pngFailed'), { cause: error })
  }
}
function exportAnalysis(analysis: Analysis) {
  const data = analysis.result
  let rows: (string | number | null | undefined)[][] = []
  if (analysis.kind === 'correlation')
    rows = [
      ['X', 'Y', 'r', 'p', 'n'],
      ...(data.cells || []).map((cell) => [cell.x, cell.y, cell.r, cell.p, cell.n]),
    ]
  else if (analysis.kind === 'regression')
    rows = [
      [pt('plotCode'), pt('observation'), pt('actual'), pt('predicted'), pt('residual')],
      ...(data.points || []).map((point) => [
        point.plot_code,
        point.observation_id,
        point.actual,
        point.predicted,
        point.residual,
      ]),
    ]
  else if (analysis.kind === 'trend')
    rows = [
      [pt('date'), pt('groupBy'), pt('mean'), pt('std'), 'n'],
      ...(data.trend_points || []).map((point) => [
        point.date,
        point.group,
        point.mean,
        point.std,
        point.n,
      ]),
    ]
  else if (analysis.kind === 'distribution')
    rows = [
      [pt('groupBy'), pt('mean'), pt('std'), 'n'],
      ...(data.groups || []).map((group) => [group.label, group.mean, group.std, group.count]),
    ]
  else if (analysis.kind === 'screen')
    rows = [
      [pt('plotCode'), pt('observation'), ...(data.traits || [])],
      ...(data.selected || []).map((plot) => [
        plot.plot_code,
        plot.observation_id,
        ...(data.traits || []).map((trait) => plot.values[trait]),
      ]),
    ]
  else
    rows = [
      [pt('factor'), 'q', 'n', pt('strata')],
      ...(data.factors || []).map((factor) => [
        factor.factor,
        factor.q,
        factor.n,
        factor.strata_count,
      ]),
    ]
  downloadCsv(`${analysis.kind}-${analysis.id.slice(0, 8)}.csv`, rows)
}
</script>
<template>
  <div class="ph-stack">
    <div v-if="!view.reportId" class="ph-analysis-layout">
      <nav class="ph-analysis-menu" :aria-label="pt('analysis')">
        <button
          v-for="item in types"
          :key="item.value"
          :class="{ active: kind === item.value }"
          :aria-pressed="kind === item.value"
          @click="chooseKind(item.value)"
        >
          <Icon :name="item.icon" :size="17" />{{ item.label }}
        </button>
      </nav>
      <section class="ph-card">
        <header>
          <span class="ph-analysis-scope-label">{{ pt('analysisScope') }}</span>
          <small class="ph-analysis-scope">{{ formScope || '—' }}</small>
          <button
            class="button small ph-spacer"
            :aria-expanded="formOpen"
            @click="formOpen = !formOpen"
          >
            <Icon name="settings" :size="13" />{{ pt('parameters')
            }}<Icon :name="formOpen ? 'chevron_up' : 'chevron_down'" :size="12" />
          </button>
        </header>
        <div v-show="formOpen" class="ph-card-content ph-stack">
          <div class="ph-field">
            <div class="ph-analysis-field-heading">
              <span>{{ pt('observations') }}</span>
              <button v-if="workbench.observationId" class="button small"
                @click="selectedObservations = [workbench.observationId]">
                {{ pt('currentObservation') }}
              </button>
            </div>
            <div class="ph-trait-list">
              <label
                v-for="observation in data.observations"
                :key="observation.id"
                class="ph-trait-chip"
                ><input
                  type="checkbox"
                  :checked="selectedObservations.includes(observation.id)"
                  @change="toggleObservation(observation.id)"
                />{{ observation.name }}</label
              >
            </div>
          </div>
          <div v-if="!observedMeasurements.length" class="ph-empty">
            <Icon name="leaf_two" :size="28" /><strong>{{ pt('noMeasurements') }}</strong
            ><button class="button" @click="view.show('measure')">{{ pt('compute') }}</button>
          </div>
          <template v-else>
            <template v-if="kind === 'regression' || kind === 'geodetector'">
              <label class="ph-field"
                ><span>{{ pt('target') }}</span
                ><YSelect
                  v-model="target"
                  :options="traits"
                  :aria-label="pt('target')"
                  width="100%"
              /></label>
              <div class="ph-field">
                <span>{{ pt('predictors') }}</span>
                <div class="ph-trait-list">
                  <label
                    v-for="trait in traits.filter((item) => item.value !== target)"
                    :key="trait.value"
                    class="ph-trait-chip"
                    ><input
                      type="checkbox"
                      :checked="predictors.includes(trait.value)"
                      @change="toggleTrait(trait.value, true)"
                    />{{ trait.label }}</label
                  >
                </div>
              </div>
            </template>
            <div v-else class="ph-field">
              <span>{{ pt('traits') }}</span>
              <div class="ph-trait-list">
                <label v-for="trait in traits" :key="trait.value" class="ph-trait-chip"
                  ><input
                    :type="['trend', 'distribution'].includes(kind) ? 'radio' : 'checkbox'"
                    name="analysis-trait"
                    :checked="selectedTraits.includes(trait.value)"
                    @change="toggleTrait(trait.value)"
                  />{{ trait.label }}<small v-if="trait.unit">{{ trait.unit }}</small></label
                >
              </div>
            </div>
            <div v-if="kind === 'screen'" class="ph-stack">
              <div v-for="trait in selectedTraits" :key="trait" class="ph-field">
                <span>{{ data.labels[trait] || trait }}</span>
                <div class="ph-field-row">
                  <input
                    v-model="ranges[trait].min"
                    class="ph-filter-input"
                    type="number"
                    step="any"
                    :placeholder="pt('minimum')"
                    :aria-label="`${data.labels[trait]} · ${pt('minimum')}`"
                  /><input
                    v-model="ranges[trait].max"
                    class="ph-filter-input"
                    type="number"
                    step="any"
                    :placeholder="pt('maximum')"
                    :aria-label="`${data.labels[trait]} · ${pt('maximum')}`"
                  />
                </div>
              </div>
            </div>
            <div class="ph-field-row">
              <label v-if="kind === 'correlation' || kind === 'regression'" class="ph-field"
                ><span>{{ pt('method') }}</span
                ><YSelect
                  v-model="method"
                  :options="methodOptions"
                  :aria-label="pt('method')"
                  width="100%"
              /></label>
              <label v-if="kind === 'regression' && method === 'ridge'" class="ph-field"
                ><span>{{ pt('ridgeAlpha') }}</span
                ><YNumber
                  v-model="alpha"
                  :min="0.0001"
                  :step="0.1"
                  :aria-label="pt('ridgeAlpha')"
                  width="100%"
              /></label>
              <label v-if="kind === 'trend' || kind === 'distribution'" class="ph-field"
                ><span>{{ pt('groupBy') }}</span
                ><YSelect
                  v-model="groupBy"
                  :options="groupOptions"
                  :aria-label="pt('groupBy')"
                  width="100%"
              /></label>
              <label v-if="kind === 'geodetector'" class="ph-field"
                ><span>{{ pt('strataBins') }}</span
                ><YNumber
                  v-model="bins"
                  :min="2"
                  :max="10"
                  :aria-label="pt('strataBins')"
                  width="100%"
              /></label>
            </div>
            <label v-if="workflowHistory.phenotype_result_set?.length" class="ph-field">
              <span>{{ wf.resultSet }}</span>
              <YSelect v-model="resultSetId" :options="[
                { value: '', label: '—' },
                ...workflowHistory.phenotype_result_set.map((row) => ({ value: row.id, label: row.created_at.slice(0, 19) })),
              ]" :aria-label="wf.resultSet" width="100%" />
            </label>
            <div class="ph-analysis-actions">
            <span v-if="readiness?.signature === analysisSignature" class="ph-count">{{ wf.valid }} {{ readiness.usable }} / {{ readiness.count }}</span>
            <button class="button" :disabled="!canAnalyze" @click="analyze(true)">{{ wf.preview }}</button>
            <button class="button primary" :disabled="!canAnalyze" @click="analyze()">
              <Icon name="beaker" :size="15" />{{ busy ? pt('computing') : pt('runAnalysis') }}
            </button>
            <button
              v-if="pendingJob"
              class="button"
              @click="workbench.openDocument('tasks')"
            >
              <Icon name="task_list_square_ltr" :size="14" />{{ pt('viewJobs') }}
            </button>
            </div>
          </template>
        </div>
      </section>
    </div>
    <div v-if="!selectedResult && historyOptions.length && !view.reportId" class="ph-result-toolbar">
      <YSelect
        :model-value="undefined"
        @update:model-value="view.analysisId = String($event)"
        :options="historyOptions"
        :placeholder="pt('analysisHistory')"
        :aria-label="pt('analysisHistory')"
        width="100%"
      />
    </div>
    <template v-if="selectedResult && result">
      <div class="ph-result-heading ph-analysis-result-heading">
        <YSelect
          v-if="historyOptions.length && !view.reportId"
          :model-value="selectedResult.id"
          :options="historyOptions"
          :aria-label="pt('analysisHistory')"
          @update:model-value="view.analysisId = $event"
        />
        <h3 v-else>{{ selectedResult.title || typeLabel(selectedResult.kind) }}</h3>
        <span v-if="result.validation === 'in_sample'" class="ph-quality warning">{{
          pt('fitOnly')
        }}</span
        ><button
          v-if="selectedResult.kind === 'distribution'"
          class="button small ph-spacer"
          @click="workbench.perform(classifyMap)"
        >
          <Icon name="map" :size="14" />{{ pt('openMap') }}</button
        ><button class="button small" :class="{ 'ph-spacer': selectedResult.kind !== 'distribution' }" @click="exportAnalysis(selectedResult)">
          <Icon name="document_arrow_down" :size="14" />{{ pt('exportCsv') }}
        </button>
        <button
          v-if="['regression', 'trend', 'distribution'].includes(selectedResult.kind)"
          class="button small"
          @click="workbench.perform(exportPng)"
        >
          <Icon name="image" :size="14" />{{ pt('exportPng') }}
        </button>
      </div>
      <div class="ph-result-toolbar">
        <strong>{{ pt('frozenScope') }}</strong><span>{{ frozenScope }}</span>
      </div>
      <div class="ph-stat-grid ph-metric-summary">
        <article class="ph-stat accent">
          <span>{{
            selectedResult.kind === 'screen' ? pt('selectedCount') : pt('sampleCount')
          }}</span
          ><strong>{{
            numberLabel(
              selectedResult.kind === 'screen' ? (result.selected || []).length : result.n,
              0,
            )
          }}</strong>
        </article>
        <template v-if="selectedResult.kind === 'regression'"
          ><article class="ph-stat">
            <span>R²</span><strong>{{ numberLabel(result.r2) }}</strong>
          </article>
          <article class="ph-stat">
            <span>RMSE</span><strong>{{ numberLabel(result.rmse) }}</strong>
          </article>
          <article class="ph-stat">
            <span>{{ pt('excluded') }}</span
            ><strong>{{ numberLabel(result.excluded_count, 0) }}</strong>
          </article></template
        >
        <template v-else
          ><article class="ph-stat">
            <span>{{ pt('observations') }}</span
            ><strong>{{ selectedResult.request.observation_ids.length }}</strong>
          </article>
          <article class="ph-stat">
            <span>{{ pt('traits') }}</span
            ><strong>{{ (result.traits || []).length }}</strong>
          </article>
          <article class="ph-stat">
            <span>{{ pt('excluded') }}</span
            ><strong>{{ numberLabel(result.excluded_count, 0) }}</strong>
          </article></template
        >
      </div>
      <section ref="chartCard" class="ph-card">
        <CorrelationChart
          v-if="selectedResult.kind === 'correlation'"
          :traits="result.traits || []"
          :labels="resultLabels"
          :cells="result.cells || []"
        />
        <ScatterChart
          v-else-if="selectedResult.kind === 'regression'"
          :points="result.points || []"
        />
        <TrendChart
          v-else-if="selectedResult.kind === 'trend'"
          :points="result.trend_points || []"
        />
        <DistributionChart
          v-else-if="selectedResult.kind === 'distribution'"
          :groups="result.groups || []"
        />
        <div v-else-if="selectedResult.kind === 'screen'" class="ph-table-scroll">
          <table class="ph-table">
            <thead>
              <tr>
                <th>{{ pt('plotCode') }}</th>
                <th>{{ pt('observation') }}</th>
                <th v-for="trait in result.traits || []" :key="trait" class="numeric">
                  {{ resultLabels[trait] || trait }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="plot in visibleScreenRows"
                :key="`${plot.observation_id}:${plot.plot_id}`"
              >
                <td>
                  <button
                    class="ph-plot-link mono"
                    :title="pt('currentPlot')"
                    @click="workbench.perform(() => locate(plot.plot_id, plot.observation_id))"
                  >
                    {{ plot.plot_code }}
                  </button>
                </td>
                <td>
                  {{
                    historicalNames[plot.observation_id] ||
                    plot.observation_id
                  }}
                </td>
                <td v-for="trait in result.traits || []" :key="trait" class="numeric">
                  {{ numberLabel(plot.values[trait]) }}
                </td>
              </tr>
            </tbody>
          </table>
          <footer v-if="(result.selected || []).length > screenPageSize" class="ph-pagination">
            <button class="button small" :disabled="screenPage === 0" @click="screenPage--">{{ pt('previous') }}</button>
            <span>{{ screenPage + 1 }} / {{ Math.ceil((result.selected || []).length / screenPageSize) }}</span>
            <button class="button small" :disabled="(screenPage + 1) * screenPageSize >= (result.selected || []).length"
              @click="screenPage++">{{ pt('next') }}</button>
          </footer>
        </div>
        <div v-else class="ph-table-scroll">
          <table class="ph-table">
            <thead>
              <tr>
                <th>{{ pt('factor') }}</th>
                <th class="numeric">{{ pt('qStatistic') }}</th>
                <th class="numeric">n</th>
                <th class="numeric">{{ pt('strata') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="factor in result.factors || []" :key="factor.factor">
                <td>{{ resultLabels[factor.factor] || factor.factor }}</td>
                <td class="numeric">{{ numberLabel(factor.q) }}</td>
                <td class="numeric">{{ factor.n }}</td>
                <td class="numeric">{{ factor.strata_count }}</td>
              </tr>
              <tr v-for="factor in result.interactions || []" :key="factor.factors.join(':')">
                <td>
                  {{ factor.factors.map((trait) => resultLabels[trait] || trait).join(' ∩ ') }}
                </td>
                <td class="numeric">{{ numberLabel(factor.q) }}</td>
                <td class="numeric">{{ factor.n }}</td>
                <td>—</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="result.warnings?.length" class="ph-notices">
          <p v-for="warning in result.warnings" :key="warning">{{ warning }}</p>
        </div>
      </section>
      <section v-if="selectedResult.kind === 'regression'" class="ph-card">
        <div class="ph-table-scroll">
          <table class="ph-table">
            <thead>
              <tr>
                <th>{{ pt('predictors') }}</th>
                <th class="numeric">{{ pt('coefficient') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>{{ pt('intercept') }}</td>
                <td class="numeric">{{ numberLabel(result.intercept, 6) }}</td>
              </tr>
              <tr v-for="coefficient in result.coefficients || []" :key="coefficient.trait">
                <td>{{ resultLabels[coefficient.trait] || coefficient.trait }}</td>
                <td class="numeric">{{ numberLabel(coefficient.coefficient, 6) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <details class="ph-formula">
        <summary>
          {{ pt('evidence') }} · {{ selectedResult.measurement_ids.length }} /
          {{ selectedResult.measurement_job_ids.length }} {{ pt('jobs') }}
        </summary>
        <code>SHA-256 · {{ selectedResult.snapshot_sha256 }}</code
        ><code>{{ selectedResult.measurement_job_ids.join(' · ') }}</code
        ><button
          v-for="file in selectedResult.files"
          :key="file"
          class="ph-file"
          @click="workbench.perform(() => showFile(file))"
        >
          {{ file }}
        </button>
      </details>
    </template>
    <section v-else class="ph-card ph-empty">
      <Icon name="data_area" :size="34" /><strong>{{ pt('noAnalysis') }}</strong>
    </section>
    <section v-if="data.relevantAnalyses.length || view.reportId" class="ph-card">
      <header>
        <Icon name="document" :size="15" />
        <h2>{{ view.reportId ? pt('reportHistory') : pt('exportReport') }}</h2>
        <span class="ph-count">{{ scopedReports.length }}</span>
        <button v-if="view.reportId" class="button small ph-spacer" @click="view.reportId = ''">{{ t('close') }}</button>
      </header>
      <div class="ph-card-content ph-stack">
        <template v-if="!view.reportId"><label class="ph-field"
          ><span>{{ pt('reportTitle') }}</span
          ><input v-model="reportTitle" type="text" maxlength="120" :aria-label="pt('reportTitle')"
        /></label>
        <div class="ph-field">
          <span>{{ pt('analysisRequired') }}</span>
          <div class="ph-trait-list">
            <label
              v-for="analysis in data.relevantAnalyses"
              :key="analysis.id"
              class="ph-trait-chip"
              ><input v-model="reportIds" type="checkbox" :value="analysis.id" />{{
                analysis.title || typeLabel(analysis.kind)
              }}
              · {{ fullTime(analysis.created_at) }}</label
            >
          </div>
        </div>
        <button
          class="button ph-submit"
          :disabled="reporting || (!reportIds.length && !selectedResult) || !reportTitle.trim()"
          @click="generateReport"
        >
          <Icon name="document_add" :size="15" />{{
            reporting ? pt('computing') : pt('exportReport')
          }}
        </button></template>
        <div v-if="scopedReports.length">
          <article
            v-for="report in scopedReports"
            :key="report.id"
            class="ph-report-item"
          >
            <Icon name="document" :size="16" />
            <div>
              <strong>{{ report.title }}</strong>
              <div>
                <button
                  v-for="file in report.files"
                  :key="file"
                  class="ph-file"
                  @click="workbench.perform(() => showFile(file))"
                >
                  {{ file.split('/').at(-1) }}
                </button>
              </div>
            </div>
            <button
              class="button small"
              @click="workbench.perform(() => showFile(report.files[0]))"
            >
              {{ pt('revealFile') }}
            </button>
          </article>
        </div>
      </div>
    </section>
  </div>
</template>
