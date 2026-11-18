<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { useAgentic } from '../agentic/workspace'
import Icon from '../app/Icon.vue'
import YSelect from '../ui/YSelect.vue'
import YNumber from '../ui/YNumber.vue'
import { fullTime } from '../agentic/time'
import { usePhenotyping } from './data'
import { numberLabel } from './zh-CN'
import { rt } from './raster-regression-zh-CN'
import ScatterChart from './ScatterChart.vue'
import { downloadChartPng } from './export'
import { usePhenotypeView } from './state'
import { useDemo } from '../demo/store'
import { useWorkflowRecords } from './workflow-ui'
import { wf } from './workflow-i18n'

type Request = components['schemas']['RasterRegressionRequest']
type Result = components['schemas']['RasterRegressionView']
type Factor = components['schemas']['RasterFactor']
type Source = components['schemas']['RegressionSamples']
const props = defineProps<{ resultId?: string }>()
const workbench = useWorkbench(),
  phenotype = usePhenotyping()
const results = ref<Result[]>([]),
  selectedId = ref(''),
  busy = ref(false),
  loading = ref(false)
const sourceKind = ref<Source['kind'] | 'model'>('measurement')
const { history: workflow } = useWorkflowRecords()
const tolerance = ref(0)
const sourceId = ref(''),
  csvPath = ref(''),
  trait = ref(''),
  responseField = ref('')
const xField = ref('x'),
  yField = ref('y'),
  crs = ref(''),
  groupField = ref(''),
  splitField = ref('')
const responseUnit = ref(''),
  modelId = ref(''),
  title = ref(rt('title'))
const factors = ref<Factor[]>([{ dataset_id: '', band: 1, name: 'factor_1' }])
const method = ref<Request['method']>('linear'),
  alpha = ref(1),
  seed = ref(42)
const splitMode = ref<Request['split_mode']>('group_holdout'),
  grouping = ref<Request['grouping']>('plot')
const fraction = ref(0.25),
  blockSize = ref(20),
  gridId = ref(''),
  chart = ref<HTMLElement>()
let pending: { signature: string; key: string } | undefined
let generation = 0
let locatedTarget = ''
const lastJob = ref('')
const formOpen = ref(true)
const rasters = computed(() =>
  workbench.datasets.filter((dataset) => dataset.data.kind === 'raster'),
)
const rasterOptions = computed(() =>
  rasters.value.map((dataset) => ({ value: dataset.id, label: dataset.name })),
)
const sampleDatasets = computed(() =>
  workbench.datasets.filter((dataset) => dataset.data.kind === sourceKind.value),
)
const selectedSource = computed(() =>
  sampleDatasets.value.find((dataset) => dataset.id === sourceId.value),
)
const columns = computed(() => (selectedSource.value?.data.meta?.columns || []) as string[])
const currentMeasurements = computed(() =>
  phenotype.measurements.filter((row) => row.observation_id === workbench.observationId),
)
const traitOptions = computed(() => [
  ...new Map(
    currentMeasurements.value.map((row) => [
      row.trait,
      { value: row.trait, label: row.trait_label },
    ]),
  ).values(),
])
const currentResults = computed(() =>
  results.value.filter((result) => result.observation_id === workbench.observationId),
)
const selectedResult = computed(
  () =>
    results.value.find((result) => result.id === selectedId.value) || currentResults.value.at(-1),
)
const validationPoints = computed(() =>
  (selectedResult.value?.points || [])
    .filter((point) => point.split !== 'train')
    .map((point) => ({ ...point, plot_code: point.plot_code || point.id })),
)
const canSubmit = computed(
  () =>
    !!workbench.observationId &&
    !!factors.value.length &&
    factors.value.every((factor) => !!factor.dataset_id && !!factor.name && factor.band > 0) &&
    (sourceKind.value === 'model'
      ? !!modelId.value
      : sourceKind.value === 'measurement'
        ? !!trait.value
        : sourceKind.value === 'field_book'
          ? !!sourceId.value && !!responseField.value.trim()
        : !!responseField.value &&
          !!responseUnit.value &&
          (sourceKind.value === 'csv' ? !!csvPath.value : !!sourceId.value) &&
          (sourceKind.value === 'vector' || (!!crs.value && !!xField.value && !!yField.value))) &&
    (sourceKind.value === 'model' ||
      splitMode.value !== 'explicit_holdout' ||
      !!splitField.value) &&
    (sourceKind.value === 'model' ||
      grouping.value === 'spatial' ||
      sourceKind.value === 'measurement' ||
      sourceKind.value === 'field_book' ||
      !!groupField.value) &&
    !busy.value,
)
watch(
  traitOptions,
  (options) => {
    if (!options.some((option) => option.value === trait.value))
      trait.value = options[0]?.value || ''
  },
  { immediate: true },
)
watch(
  [trait, currentMeasurements],
  () => {
    if (sourceKind.value === 'measurement')
      responseUnit.value =
        currentMeasurements.value.find((row) => row.trait === trait.value)?.unit || '1'
  },
  { immediate: true },
)
watch(sourceKind, (kind) => {
  sourceId.value = ''
  grouping.value = kind === 'measurement' || kind === 'field_book' ? 'plot' : 'spatial'
  if (kind === 'field_book') splitMode.value = 'group_holdout'
  responseUnit.value =
    kind === 'measurement'
      ? currentMeasurements.value.find((row) => row.trait === trait.value)?.unit || '1'
      : ''
})
watch(modelId, (id) => {
  const model = results.value.find((result) => result.id === id)?.model
  if (!model) return
  responseUnit.value = model.response_unit
  factors.value = model.feature_names.map((name, index) => ({
    dataset_id: factors.value[index]?.dataset_id || '',
    band: factors.value[index]?.band || 1,
    name,
  }))
})
watch(
  rasters,
  (values) => {
    for (const factor of factors.value)
      if (!values.some((dataset) => dataset.id === factor.dataset_id)) factor.dataset_id = ''
  },
  { immediate: true },
)
async function refresh() {
  if (!workbench.workspace.path) return
  const current = ++generation
  loading.value = true
  try {
    const rows = unwrap(await api().GET('/api/v1/raster-regressions'))
    if (current === generation) results.value = rows
  } finally {
    if (current === generation) loading.value = false
  }
}
watch(
  () => workbench.workspace.path,
  () => {
    generation++
    results.value = []
    selectedId.value = ''
    locatedTarget = ''
    pending = undefined
    if (workbench.workspace.path) void workbench.perform(refresh)
  },
  { immediate: true },
)
watch(
  () => workbench.observationId,
  () => {
    selectedId.value = ''
    locatedTarget = ''
    factors.value = [{ dataset_id: '', band: 1, name: 'factor_1' }]
  },
)
watch(
  () =>
    workbench.jobs
      .filter((job) => job.type === 'raster_regression')
      .map((job) => `${job.id}:${job.state}`)
      .join('|'),
  () => {
    if (workbench.workspace.path) void workbench.perform(refresh)
  },
)
watch(selectedResult, (result) => {
  if (result) selectedId.value = result.id
  formOpen.value = !result
})
watch(
  [() => props.resultId, results],
  ([id]) => {
    if (!id) {
      locatedTarget = ''
      return
    }
    if (id !== locatedTarget && results.value.some((result) => result.id === id)) {
      selectedId.value = id
      locatedTarget = id
    }
  },
  { immediate: true },
)
function bandOptions(factor: Factor) {
  const dataset = rasters.value.find((value) => value.id === factor.dataset_id)
  const count = Number(dataset?.data.meta?.count || 1)
  return Array.from({ length: count }, (_, index) => ({
    value: index + 1,
    label: String(index + 1),
  }))
}
async function chooseCsv() {
  const paths = await window.yzpt.dialogs.open('table')
  if (paths[0]) csvPath.value = paths[0]
}
async function submit() {
  if (!canSubmit.value) return
  const samples: Source | undefined =
    sourceKind.value === 'model'
      ? undefined
      : {
          kind: sourceKind.value,
          dataset_id: sourceKind.value !== 'field_book' ? sourceId.value || undefined : undefined,
          field_book_id: sourceKind.value === 'field_book' ? sourceId.value : undefined,
          tolerance_days: sourceKind.value === 'field_book' ? tolerance.value : undefined,
          csv_path: csvPath.value || undefined,
          trait: trait.value || undefined,
          response_field: responseField.value,
          x_field: xField.value,
          y_field: yField.value,
          crs: crs.value,
          group_field: groupField.value,
          split_field: splitField.value,
        }
  const body: Request = {
    observation_id: workbench.observationId,
    factors: factors.value.map((factor) => ({ ...factor })),
    samples,
    method: method.value,
    ridge_alpha: alpha.value,
    split_mode: splitMode.value,
    grouping: grouping.value,
    validation_fraction: fraction.value,
    seed: seed.value,
    spatial_block_size_m: blockSize.value,
    prediction_grid_dataset_id: gridId.value || undefined,
    response_unit: responseUnit.value,
    title: title.value || rt('title'),
    reuse_model_id: sourceKind.value === 'model' ? modelId.value : undefined,
  }
  const signature = JSON.stringify({ workspace: workbench.workspace.path, body })
  if (!pending || pending.signature !== signature) pending = { signature, key: crypto.randomUUID() }
  busy.value = true
  try {
    await workbench.perform(async () => {
      const job = unwrap(
        await api().POST('/api/v1/raster-regressions', {
          body,
          headers: { 'Idempotency-Key': pending!.key },
        }),
      )
      pending = undefined
      lastJob.value = job.id
      if (!workbench.jobs.some((item) => item.id === job.id)) workbench.jobs.push(job)
    })
  } finally {
    busy.value = false
  }
}
async function openPrediction() {
  const result = selectedResult.value
  if (!result || !(await workbench.switchObservation(result.observation_id))) return
  await workbench.refreshData()
  workbench.datasetId = result.dataset_id
  if (useDemo().active) await useDemo().focusRaster(result.dataset_id)
  if (workbench.vectorStyle.field === '__measurement') {
    usePhenotypeView().thematic = null
    workbench.vectorStyle.mode = 'single'
    workbench.vectorStyle.field = 'variety'
  }
  if (useWorkbenchMode().mode === 'agentic') useAgentic().showDocument('map')
  else workbench.openDocument('map')
  await nextTick()
  workbench.mapAction('extent')
}
async function showFile(path: string) {
  if (workbench.workspace.path)
    await window.yzpt.shell.show(`${workbench.workspace.path}\\${path.replaceAll('/', '\\')}`)
}
async function exportPng() {
  const svg = chart.value?.querySelector('svg')
  if (svg && selectedResult.value)
    await downloadChartPng(svg, `raster-regression-${selectedResult.value.job_id}.png`)
}
</script>
<template>
  <div class="ph-stack raster-regression-panel">
    <div class="ph-result-heading">
      <h3>{{ rt('title') }}</h3>
      <span class="ph-spacer" /><button
        class="button small"
        :aria-expanded="formOpen"
        @click="formOpen = !formOpen"
      >
        <Icon name="settings" :size="14" />{{ rt('configure')
        }}<Icon :name="formOpen ? 'chevron_up' : 'chevron_down'" :size="12" /></button
      ><button class="button small" :disabled="loading" @click="workbench.perform(refresh)">
        <Icon name="arrow_clockwise" :size="14" />{{ rt('refresh') }}
      </button>
    </div>
    <div v-show="formOpen" class="ph-stack">
      <div class="ph-compute-layout">
        <section class="ph-card">
          <header>
            <Icon name="location" :size="15" />
            <h2>{{ rt('response') }}</h2>
          </header>
          <div class="ph-card-content ph-stack">
            <label class="ph-field"
              ><span>{{ rt('source') }}</span
              ><YSelect
                v-model="sourceKind"
                :options="
                  [...(['measurement', 'vector', 'table', 'csv', 'model'] as const)
                    .map((value) => ({ value, label: rt(value) })),
                    { value: 'field_book', label: wf.fieldBook }]
                "
                :aria-label="rt('source')"
                width="100%"
            /></label>
            <label v-if="sourceKind === 'measurement'" class="ph-field"
              ><span>{{ rt('trait') }}</span
              ><YSelect
                v-model="trait"
                :options="traitOptions"
                :aria-label="rt('trait')"
                width="100%"
            /></label>
            <template v-else-if="sourceKind === 'model'"
              ><label class="ph-field"
                ><span>{{ rt('modelName') }}</span
                ><YSelect
                  v-model="modelId"
                  :options="
                    results.map((result) => ({
                      value: result.id,
                      label: `${result.title} · ${fullTime(result.created_at)}`,
                    }))
                  "
                  :aria-label="rt('modelName')"
                  width="100%" /></label
            ></template>
            <template v-else-if="sourceKind === 'field_book'">
              <label class="ph-field"><span>{{ wf.fieldBook }}</span>
                <YSelect v-model="sourceId" :options="(workflow.field_book || [])
                  .map((row) => ({ value: row.id, label: fullTime(row.created_at) }))"
                  :aria-label="wf.fieldBook" width="100%" />
              </label>
              <label class="ph-field"><span>{{ wf.variable_id }}</span><input v-model="responseField" /></label>
              <label class="ph-field"><span>{{ wf.tolerance }}</span>
                <YNumber v-model="tolerance" :min="0" :max="365" :step="1" :aria-label="wf.tolerance" width="100%" />
              </label>
            </template>
            <template v-else>
              <label v-if="sourceKind !== 'csv'" class="ph-field"
                ><span>{{ rt('response') }}</span
                ><YSelect
                  v-model="sourceId"
                  :options="
                    sampleDatasets.map((dataset) => ({ value: dataset.id, label: dataset.name }))
                  "
                  :aria-label="rt('response')"
                  width="100%"
              /></label>
              <template v-else
                ><button class="button" @click="workbench.perform(chooseCsv)">
                  <Icon name="folder_open" :size="14" />{{ rt('chooseCsv') }}</button
                ><span
                  v-if="csvPath"
                  class="mono muted"
                  style="font-size: 10px; overflow-wrap: anywhere"
                  >{{ csvPath }}</span
                ></template
              >
              <label class="ph-field"
                ><span>{{ rt('responseField') }}</span
                ><YSelect
                  v-if="columns.length"
                  v-model="responseField"
                  :options="columns.map((value) => ({ value, label: value }))"
                  :aria-label="rt('responseField')"
                  width="100%" /><input
                  v-else
                  v-model="responseField"
                  type="text"
                  :aria-label="rt('responseField')"
              /></label>
              <template v-if="sourceKind !== 'vector'"
                ><div class="ph-field-row">
                  <label class="ph-field"
                    ><span>{{ rt('xField') }}</span
                    ><input v-model="xField" type="text" :aria-label="rt('xField')" /></label
                  ><label class="ph-field"
                    ><span>{{ rt('yField') }}</span
                    ><input v-model="yField" type="text" :aria-label="rt('yField')"
                  /></label>
                </div>
                <label class="ph-field"
                  ><span>{{ rt('crs') }}</span
                  ><input
                    v-model="crs"
                    type="text"
                    placeholder="EPSG:32650"
                    :aria-label="rt('crs')" /></label
              ></template>
            </template>
            <label v-if="sourceKind !== 'field_book'" class="ph-field"
              ><span>{{ rt('unit') }}</span
              ><input
                v-model="responseUnit"
                type="text"
                :readonly="sourceKind === 'measurement' || sourceKind === 'model'"
                :aria-label="rt('unit')"
            /></label>
          </div>
        </section>
        <section class="ph-card">
          <header>
            <Icon name="image_multiple" :size="15" />
            <h2>{{ rt('factors') }}</h2>
            <span class="ph-count">{{ factors.length }}</span>
          </header>
          <div class="ph-card-content ph-stack">
            <div v-for="(factor, index) in factors" :key="index" class="rr-factor ph-stack">
              <label class="ph-field"
                ><span>{{ rt('factor') }} {{ index + 1 }}</span
                ><YSelect
                  v-model="factor.dataset_id"
                  :options="rasterOptions"
                  :aria-label="`${rt('factor')} ${index + 1}`"
                  :placeholder="rt('noRaster')"
                  width="100%"
              /></label>
              <div class="ph-field-row">
                <label class="ph-field"
                  ><span>{{ rt('band') }}</span
                  ><YSelect
                    v-model="factor.band"
                    :options="bandOptions(factor)"
                    :aria-label="rt('band')"
                    width="100%" /></label
                ><label class="ph-field"
                  ><span>{{ rt('factorName') }}</span
                  ><input
                    v-model="factor.name"
                    type="text"
                    :readonly="sourceKind === 'model'"
                    :aria-label="rt('factorName')"
                /></label>
              </div>
              <button
                v-if="factors.length > 1"
                class="button small"
                @click="factors.splice(index, 1)"
              >
                {{ rt('remove') }}
              </button>
            </div>
            <button
              class="button"
              :disabled="factors.length >= 12 || sourceKind === 'model'"
              @click="
                factors.push({ dataset_id: '', band: 1, name: `factor_${factors.length + 1}` })
              "
            >
              <Icon name="add" :size="14" />{{ rt('addFactor') }}
            </button>
            <label class="ph-field"
              ><span>{{ rt('grid') }}</span
              ><YSelect
                v-model="gridId"
                :options="[{ value: '', label: rt('firstFactor') }, ...rasterOptions]"
                :aria-label="rt('grid')"
                width="100%"
            /></label>
          </div>
        </section>
      </div>
      <section class="ph-card">
        <header>
          <Icon name="target" :size="15" />
          <h2>{{ rt('validation') }}</h2>
        </header>
        <div class="ph-card-content ph-stack">
          <div v-if="sourceKind !== 'model'" class="rr-parameter-grid">
            <label class="ph-field"
              ><span>{{ rt('method') }}</span
              ><YSelect
                v-model="method"
                :options="[
                  { value: 'linear', label: rt('linear') },
                  { value: 'ridge', label: rt('ridge') },
                ]"
                :aria-label="rt('method')"
                width="100%" /></label
            ><label v-if="method === 'ridge'" class="ph-field"
              ><span>{{ rt('alpha') }}</span
              ><YNumber
                v-model="alpha"
                :min="0.0001"
                :step="0.1"
                :aria-label="rt('alpha')"
                width="100%" /></label
            ><label class="ph-field"
              ><span>{{ rt('splitMode') }}</span
              ><YSelect
                v-model="splitMode"
                :options="[
                  { value: 'group_holdout', label: rt('grouped') },
                  { value: 'explicit_holdout', label: rt('explicit') },
                ]"
                :disabled="sourceKind === 'field_book'"
                :aria-label="rt('splitMode')"
                width="100%" /></label
            ><label class="ph-field"
              ><span>{{ rt('grouping') }}</span
              ><YSelect
                v-model="grouping"
                :options="[
                  { value: 'plot', label: rt('plot') },
                  { value: 'spatial', label: rt('spatial') },
                  { value: 'source', label: rt('sourceGroup') },
                ]"
                :disabled="sourceKind === 'field_book'"
                :aria-label="rt('grouping')"
                width="100%" /></label
            ><label v-if="grouping === 'spatial'" class="ph-field"
              ><span>{{ rt('blockSize') }}</span
              ><YNumber
                v-model="blockSize"
                :min="0.01"
                :step="1"
                :aria-label="rt('blockSize')"
                width="100%" /></label
            ><label
              v-if="grouping === 'source' || (grouping === 'plot' && !['measurement', 'field_book'].includes(sourceKind))"
              class="ph-field"
              ><span>{{ rt('groupField') }}</span
              ><input
                v-model="groupField"
                type="text"
                placeholder="plot_code"
                :aria-label="rt('groupField')" /></label
            ><label v-if="splitMode === 'explicit_holdout'" class="ph-field"
              ><span>{{ rt('splitField') }}</span
              ><input
                v-model="splitField"
                type="text"
                placeholder="split"
                :aria-label="rt('splitField')" /></label
            ><template v-else
              ><label class="ph-field"
                ><span>{{ rt('fraction') }}</span
                ><YNumber
                  v-model="fraction"
                  :min="0.1"
                  :max="0.5"
                  :step="0.05"
                  :aria-label="rt('fraction')"
                  width="100%" /></label
              ><label class="ph-field"
                ><span>{{ rt('seed') }}</span
                ><YNumber
                  v-model="seed"
                  :min="0"
                  :max="2147483647"
                  :aria-label="rt('seed')"
                  width="100%" /></label
            ></template>
          </div>
          <label class="ph-field"
            ><span>{{ rt('titleField') }}</span
            ><input
              v-model="title"
              type="text"
              maxlength="120"
              :aria-label="rt('titleField')" /></label
          ><button class="button primary ph-submit" :disabled="!canSubmit" @click="submit">
            <Icon name="data_area" :size="16" />{{
              busy ? rt('running') : sourceKind === 'model' ? rt('apply') : rt('run')
            }}</button
          ><button v-if="lastJob" class="button" @click="workbench.openDocument('tasks')">
            <Icon name="task_list_square_ltr" :size="14" />{{ rt('jobs') }}
          </button>
        </div>
      </section>
    </div>
    <template v-if="selectedResult">
      <YSelect
        v-model="selectedId"
        :options="
          results.map((result) => ({
            value: result.id,
            label: `${result.title} · ${fullTime(result.created_at)}`,
          }))
        "
        :aria-label="rt('results')"
        width="100%"
      />
      <div class="ph-result-heading">
        <h3>{{ selectedResult.title }}</h3>
        <small class="ph-spacer">{{ fullTime(selectedResult.created_at) }}</small
        ><button class="button" @click="workbench.perform(openPrediction)">
          <Icon name="map" :size="14" />{{ rt('predictionMap') }}
        </button>
      </div>
      <div class="ph-stat-grid">
        <article
          class="ph-stat"
          :class="{
            accent:
              selectedResult.validation_metrics?.r2 !== null &&
              selectedResult.validation_metrics?.r2 !== undefined &&
              selectedResult.validation_metrics.r2 >= 0,
          }"
        >
          <span>{{ rt('holdout') }} · R²</span
          ><strong>{{ numberLabel(selectedResult.validation_metrics?.r2) }}</strong>
        </article>
        <article class="ph-stat">
          <span>{{ rt('holdout') }} · RMSE</span
          ><strong>{{ numberLabel(selectedResult.validation_metrics?.rmse) }}</strong>
        </article>
        <article class="ph-stat">
          <span>{{ rt('samples') }} · {{ rt('holdout') }}</span
          ><strong>{{ numberLabel(selectedResult.validation_metrics?.n, 0) }}</strong>
        </article>
        <article class="ph-stat">
          <span>{{ rt('extrapolation') }}</span
          ><strong>{{ numberLabel(selectedResult.extrapolation_pixel_count, 0) }}</strong>
        </article>
      </div>
      <section class="ph-card">
        <div class="ph-table-scroll">
          <table class="ph-table">
            <thead>
              <tr>
                <th />
                <th class="numeric">n</th>
                <th class="numeric">R²</th>
                <th class="numeric">RMSE</th>
                <th class="numeric">MAE</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in [
                  { label: rt('train'), metrics: selectedResult.train_metrics },
                  { label: rt('holdout'), metrics: selectedResult.validation_metrics },
                ]"
                :key="item.label"
              >
                <th>{{ item.label }}</th>
                <td class="numeric">{{ numberLabel(item.metrics?.n, 0) }}</td>
                <td class="numeric">{{ numberLabel(item.metrics?.r2) }}</td>
                <td class="numeric">{{ numberLabel(item.metrics?.rmse) }}</td>
                <td class="numeric">{{ numberLabel(item.metrics?.mae) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="ph-notices">
          <p v-for="warning in selectedResult.warnings" :key="warning">{{ warning }}</p>
        </div>
      </section>
      <section v-if="validationPoints.length" ref="chart" class="ph-card">
        <header>
          <h2>{{ rt('residuals') }}</h2>
          <button class="button small ph-spacer" @click="workbench.perform(exportPng)">
            {{ rt('png') }}
          </button>
        </header>
        <ScatterChart :points="validationPoints" />
      </section>
      <section class="ph-card">
        <header>
          <h2>{{ rt('coefficients') }}</h2>
          <span class="ph-count">{{ selectedResult.model.method }}</span>
        </header>
        <div class="ph-table-scroll">
          <table class="ph-table">
            <tbody>
              <tr>
                <th>{{ rt('intercept') }}</th>
                <td class="numeric">{{ numberLabel(selectedResult.model.intercept, 6) }}</td>
              </tr>
              <tr v-for="(coefficient, index) in selectedResult.model.coefficients" :key="index">
                <th>{{ selectedResult.model.feature_names[index] }}</th>
                <td class="numeric">{{ numberLabel(coefficient, 6) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <details class="ph-formula">
        <summary>{{ rt('sourceFiles') }}</summary>
        <button
          v-for="file in selectedResult.files"
          :key="file"
          class="ph-file"
          style="display: block; margin-top: 8px"
          @click="workbench.perform(() => showFile(file))"
        >
          {{ file }}</button
        ><code>{{ JSON.stringify(selectedResult.environment) }}</code>
      </details>
    </template>
    <section v-else class="ph-card ph-empty">
      <Icon name="data_area" :size="32" /><strong>{{ rt('noResults') }}</strong>
    </section>
  </div>
</template>
<style scoped>
.rr-factor {
  border-bottom: 1px solid var(--yz-border);
  padding-bottom: 14px;
}
.rr-parameter-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(155px, 1fr));
  gap: 14px;
}
</style>
