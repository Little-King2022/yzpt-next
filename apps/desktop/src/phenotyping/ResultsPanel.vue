<script setup lang="ts">
import { computed, nextTick, onActivated, onDeactivated, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import { openEntityPage } from '../app/classicNavigation'
import Icon from '../app/Icon.vue'
import YSelect from '../ui/YSelect.vue'
import YDialog from '../ui/YDialog.vue'
import { useWorkbench } from '../stores/workbench'
import { usePhenotyping, traitChoices, traitKey, type Measurement } from './data'
import { numberLabel, pt, qcLabel } from './zh-CN'
import { downloadCsv } from './export'
import { usePhenotypeView } from './state'
import { useAgentic } from '../agentic/workspace'
import { useWorkbenchMode } from '../stores/mode'
import FrozenBoundary from './FrozenBoundary.vue'
import MeasurementQuality from './MeasurementQuality.vue'
import { measurementQuality, type QualityGroup } from './quality'
import type { phenotypeZh } from './zh-CN'

const props = defineProps<{ heightOnly?: boolean }>()
const data = usePhenotyping(),
  workbench = useWorkbench(),
  view = usePhenotypeView()
const query = ref(''),
  trait = ref(''),
  observation = ref(''),
  quality = ref('all'),
  page = ref(0)
const pageSize = 75
const tableScroll = ref<HTMLElement>()
const qualityDetail = ref<Measurement | null>(null)
let qualityTrigger: HTMLElement | null = null
function openQualityDetail(row: Measurement, trigger: HTMLElement) {
  qualityTrigger = trigger
  qualityDetail.value = row
}
function restoreQualityFocus(event: Event) {
  event.preventDefault()
  if (qualityTrigger?.isConnected) qualityTrigger.focus({ preventScroll: true })
  qualityTrigger = null
}
const qualityDialogOpen = computed({
  get: () => !!qualityDetail.value,
  set: (open: boolean) => { if (!open) qualityDetail.value = null },
})
const qualityGroups = computed(() => qualityDetail.value ? measurementQuality(qualityDetail.value).groups : [])
const qualityGroupLabels: Record<QualityGroup, keyof typeof phenotypeZh> = {
  quality: 'qcCount', validation: 'qualityValidation', method: 'qualityMethod', runtime: 'qualityRuntime',
}
watch(() => workbench.workspace.path, () => { qualityDetail.value = null })
function resetTableScroll() {
  if (tableScroll.value) tableScroll.value.scrollTop = 0
}
onActivated(resetTableScroll)
onDeactivated(() => { qualityDetail.value = null })
watch(page, async () => {
  await nextTick()
  resetTableScroll()
})
const jobRows = ref<Measurement[]>([])
const classLayerId = computed(() => {
  const job = workbench.jobs.find((item) => item.id === view.evidence?.jobId)
  return job?.params.algorithm === 'semantic_coverage' ? job.result?.dataset_id : undefined
})
const rows = computed(() => view.evidence
  ? (view.evidence.jobId ? jobRows.value : view.evidence.rows)
  : props.heightOnly ? data.measurements.filter(row => row.trait === 'plant_height') : data.measurements)
watch(() => view.evidence, (evidence, _, cleanup) => {
  jobRows.value = []
  query.value = trait.value = observation.value = ''
  quality.value = 'all'
  if (!evidence?.jobId) return
  let active = true
  cleanup(() => { active = false })
  void workbench.perform(async () => {
    const response = await api().GET('/api/v1/phenotyping/measurements', {
      params: { query: { job_id: evidence.jobId } },
    })
    if (active && view.evidence === evidence) jobRows.value = unwrap(response)
  })
}, { immediate: true })
const filtered = computed(() =>
  rows.value.filter((row) => {
    if (trait.value && traitKey(row) !== trait.value) return false
    if (observation.value && row.observation_id !== observation.value) return false
    if (quality.value === 'flagged' && !row.qc.length) return false
    if (quality.value === 'passed' && (row.qc.length || (row.value === null && !row.value_text)))
      return false
    if (quality.value === 'missing' && (row.value !== null || row.value_text)) return false
    const text =
      `${row.plot_code} ${String(row.plot_properties?.variety || '')}`.toLocaleLowerCase()
    return !query.value.trim() || text.includes(query.value.trim().toLocaleLowerCase())
  }),
)
const visible = computed(() =>
  filtered.value.slice(page.value * pageSize, (page.value + 1) * pageSize),
)
const plotCount = computed(
  () => new Set(filtered.value.filter((row) => row.sampling_scope !== 'raster')
    .map((row) => `${row.observation_id}:${row.plot_id}`)).size,
)
const flagged = computed(() => filtered.value.filter((row) => row.qc.length).length)
function groundLabel(row: Measurement) {
  return row.ground_method === 'dtm' ? pt('dtmGround') : pt('fitGround')
}
const stages = computed(() => {
  if (!props.heightOnly) return []
  const groups = new Map<string, { row: Measurement; values: number[]; total: number }>()
  for (const row of filtered.value) {
    const key = row.observation_id + ':' + traitKey(row)
    const group = groups.get(key) || { row, values: [], total: 0 }
    group.total++
    if (row.value !== null && !row.qc.length) group.values.push(row.value)
    groups.set(key, group)
  }
  return Array.from(groups, ([key, { row, values, total }]) => {
    values.sort((a, b) => a - b)
    const n = values.length
    const median = n ? (values[Math.floor((n-1)/2)] + values[Math.floor(n/2)]) / 2 : null
    return { key, row, total, n, median, min: values[0], max: values[n-1] }
  }).sort((a, b) => a.row.observed_at.localeCompare(b.row.observed_at))
})
const heightDomain = computed(() => {
  const valid = stages.value.filter(item => item.n)
  return { min: Math.min(0, ...valid.map(item => item.min)), max: Math.max(0, ...valid.map(item => item.max)) }
})
function heightPosition(value: number) {
  const { min, max } = heightDomain.value
  return max > min ? 100 * (value - min) / (max - min) : 50
}
const observationOptions = computed(() => [
  { value: '', label: pt('observations') },
  ...data.observations.map((record) => ({ value: record.id, label: record.name })),
])
const traitOptions = computed(() => [{ value: '', label: pt('traits') }, ...traitChoices(rows.value)])
watch([query, trait, observation, quality, rows], async () => {
  page.value = 0
  await nextTick()
  resetTableScroll()
})
function observationName(id: string) {
  return data.observations.find((item) => item.id === id)?.name || id.slice(0, 8)
}
async function locate(row: Measurement) {
  if (!(await workbench.switchObservation(row.observation_id))) return
  if (workbench.dirty || (row.geometry_version ? row.qc.includes('stale_geometry') :
      workbench.collection.revision !== row.plot_revision) ||
      row.qc.includes('source_changed') ||
      !workbench.datasets.some((item) => item.id === row.dataset_id))
    throw new Error(pt('historicalSource'))
  workbench.datasetId = row.dataset_id
  workbench.selectedIds = [row.plot_id]
  showMap()
  await nextTick()
  workbench.mapAction('fitPlots', 'selection')
}
function showMap() {
  if (useWorkbenchMode().mode === 'agentic') useAgentic().showDocument('map')
  else workbench.openDocument('map')
}
async function openClassRaster() {
  if (classLayerId.value) await openEntityPage('dataset', classLayerId.value, showMap)
}
async function thematicMap() {
  const observationId = observation.value
  if (!trait.value || !observationId) return
  const rows = filtered.value.filter(
    (row) => row.observation_id === observationId && traitKey(row) === trait.value,
  )
  if (!rows.length || !(await workbench.switchObservation(observationId))) return
  if (workbench.dirty || rows.some((row) => row.plot_revision !== workbench.collection.revision ||
      row.qc.includes('source_deleted') || row.qc.includes('source_changed') || row.qc.includes('stale_geometry'))) throw new Error(pt('historicalSource'))
  workbench.datasetId = rows[0].dataset_id
  view.thematic = {
    observationId,
    trait: trait.value,
    label: rows[0].trait_label,
    unit: rows[0].unit,
    values: Object.fromEntries(rows.map((row) => [row.plot_id, row.value_text || row.value])),
  }
  workbench.vectorStyle.mode = rows.some((row) => row.value_text) ? 'categorized' : 'graduated'
  workbench.vectorStyle.field = '__measurement'
  showMap()
  await nextTick()
  workbench.mapAction('fitPlots', 'all')
}
function exportCsv() {
  downloadCsv('phenotype-measurements.csv', [
    [
      pt('plotCode'),
      pt('observation'),
      pt('date'),
      pt('stage'), pt('groundReference'),
      pt('variety'),
      pt('traits'),
      pt('value'),
      pt('unit'),
      pt('effectiveSamples'),
      pt('sampleUnit'),
      pt('quality'),
      pt('sourceJob'),
      pt('revision'),
      'SHA-256',
      pt('variableId'),
      pt('methodSignature'),
    ],
    ...filtered.value.map((row) => [
      row.plot_code,
      observationName(row.observation_id),
      row.observed_at,
      row.growth_stage || '', row.ground_method ? groundLabel(row) : '',
      String(row.plot_properties?.variety || ''),
      row.trait_label,
      row.value_text || row.value,
      row.unit,
      row.sample_unit === 'leaf_candidate' ? row.count : row.valid_pixel_count,
      row.sample_unit === 'leaf_candidate' ? pt('candidateSample') : pt('pixelSample'),
      row.qc.join(';'),
      row.job_id,
      row.plot_revision,
      row.input_sha256,
      row.variable_id,
      row.method_signature,
    ]),
  ])
}
async function reveal(file: string) {
  if (workbench.workspace.path)
    await window.yzpt.shell.showResult(workbench.workspace.path, file)
}
</script>
<template>
  <div class="ph-stack ph-results-panel">
    <section v-if="stages.length" class="ph-card">
      <header><h2>{{ pt('plantHeight') }}</h2></header>
      <div class="ph-table-scroll"><table class="ph-table">
        <thead><tr><th>{{ pt('observation') }}</th><th>{{ pt('stage') }}</th><th>{{ pt('groundReference') }}</th>
          <th>{{ pt('passed') }} / {{ pt('records') }}</th><th>{{ pt('heightRange') }} (m)</th><th class="numeric">{{ pt('heightMedian') }} (m)</th></tr></thead>
        <tbody><tr v-for="item in stages" :key="item.key">
          <td>{{ observationName(item.row.observation_id) }}<small>{{ item.row.observed_at.slice(0, 10) }}</small></td>
          <td>{{ item.row.growth_stage || '—' }}</td><td>{{ groundLabel(item.row) }}</td>
          <td>{{ item.n }} / {{ item.total }}</td>
          <td><template v-if="item.median !== null">
            <div class="ph-height-range" aria-hidden="true">
              <i :style="{ left: heightPosition(item.min) + '%', right: (100-heightPosition(item.max)) + '%' }" />
              <b :style="{ left: heightPosition(item.median) + '%' }" />
            </div><small>{{ numberLabel(item.min, 3) }} – {{ numberLabel(item.max, 3) }}</small>
          </template><span v-else>—</span></td><td class="numeric">{{ numberLabel(item.median, 3) }}</td>
        </tr></tbody>
      </table></div>
    </section>
    <div v-if="view.evidence" class="ph-result-toolbar">
      <strong>{{ pt('frozenEvidence') }}</strong>
      <span v-if="view.evidence.sourceUnavailable" class="ph-quality warning">{{ pt('sourceUnavailable') }}</span>
      <button v-for="file in view.evidence.files" :key="file" class="button small"
        @click="workbench.perform(() => reveal(file))">{{ file.split('/').at(-1) }}</button>
      <button v-if="classLayerId" class="button small" @click="workbench.perform(openClassRaster)">
        <Icon name="map" :size="14" />{{ pt('classRaster') }}
      </button>
      <button class="button small ph-spacer" @click="view.evidence = null">{{ t('close') }}</button>
    </div>
    <FrozenBoundary v-if="view.evidence?.plotSnapshot" :snapshot="view.evidence.plotSnapshot" />
    <div class="ph-stat-grid ph-metric-summary">
      <article class="ph-stat">
        <span>{{ pt('plots') }}</span
        ><strong>{{ numberLabel(plotCount, 0) }}</strong>
      </article>
      <article class="ph-stat accent">
        <span>{{ pt('traits') }}</span
        ><strong>{{ numberLabel(new Set(filtered.map(traitKey)).size, 0) }}</strong>
      </article>
      <article class="ph-stat">
        <span>{{ pt('records') }}</span
        ><strong>{{ numberLabel(filtered.length, 0) }}</strong>
      </article>
      <article class="ph-stat">
        <span>{{ pt('qcCount') }}</span
        ><strong>{{ numberLabel(flagged, 0) }}</strong>
      </article>
    </div>
    <section v-if="!rows.length" class="ph-card ph-empty">
      <Icon name="leaf_two" :size="36" /><strong>{{ pt('noMeasurements') }}</strong
      ><button v-if="!view.evidence && !heightOnly" class="button primary" @click="view.show('measure')">
        <Icon name="beaker" :size="14" />{{ pt('compute') }}
      </button>
    </section>
    <template v-else>
      <div class="ph-result-toolbar">
        <input
          v-model="query"
          class="ph-filter-input ph-search"
          type="search"
          :placeholder="pt('search')"
          :aria-label="pt('search')"
        />
        <YSelect v-model="trait" :options="traitOptions" :aria-label="pt('traits')" />
        <YSelect
          v-model="observation"
          :options="observationOptions"
          :aria-label="pt('observation')"
        />
        <YSelect
          v-model="quality"
          :options="[
            { value: 'all', label: pt('allQuality') },
            { value: 'passed', label: pt('passed') },
            { value: 'flagged', label: pt('flagged') },
            { value: 'missing', label: pt('missing') },
          ]"
          :aria-label="pt('quality')"
        />
        <button
          class="button"
          :disabled="!!view.evidence || !trait || !observation || !filtered.some(row => row.sampling_scope !== 'raster')"
          @click="workbench.perform(thematicMap)"
        >
          <Icon name="map" :size="14" />{{ pt('openMap') }}
        </button>
        <button class="button ph-spacer" :disabled="!filtered.length" @click="exportCsv">
          <Icon name="document_arrow_down" :size="14" />{{ pt('exportCsv') }}
        </button>
      </div>
      <section class="ph-card ph-results-card">
        <div v-if="!filtered.length" class="ph-empty">
          <Icon name="search" :size="30" /><strong>{{ pt('noSelection') }}</strong>
        </div>
        <div v-else ref="tableScroll" class="ph-table-scroll ph-results-table">
          <table class="ph-table">
            <thead>
              <tr>
                <th>{{ pt('plotCode') }}</th>
                <th>{{ pt('traits') }}</th>
                <th class="numeric">{{ pt('value') }}</th>
                <th>{{ pt('unit') }}</th>
                <th class="numeric">{{ pt('effectiveSamples') }}</th>
                <th class="ph-quality-column">{{ pt('quality') }}</th>
                <th>{{ pt('source') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in visible" :key="row.id">
                <td>
                  <button
                    class="ph-plot-link mono"
                    :aria-label="`${pt('locate')} ${row.plot_code}`"
                    :disabled="!!view.evidence || row.sampling_scope === 'raster' || row.qc.includes('stale_geometry') || row.qc.includes('source_deleted')"
                    @click="workbench.perform(() => locate(row))"
                  >
                    {{ row.plot_code }}</button
                  ><small>{{
                    String(row.plot_properties?.variety || '') ||
                    observationName(row.observation_id)
                  }}</small>
                </td>
                <td>
                  {{ row.trait_label }}<small>{{ row.observed_at.slice(0, 10) }} {{ row.growth_stage }}</small>
                  <small v-if="row.ground_method">{{ groundLabel(row) }}</small>
                </td>
                <td class="numeric ph-measurement-value">{{ row.value_text || numberLabel(row.value) }}</td>
                <td>{{ row.unit || '—' }}</td>
                <td class="numeric">
                  {{
                    numberLabel(
                      row.sample_unit === 'leaf_candidate' ? row.count : row.valid_pixel_count,
                      0,
                    )
                  }}<small>{{
                    row.sample_unit === 'leaf_candidate' ? pt('candidateSample') : pt('pixelSample')
                  }}</small>
                </td>
                <td class="ph-quality-column">
                  <MeasurementQuality :row="row" @details="openQualityDetail(row, $event)" />
                </td>
                <td>
                  <details>
                    <summary>{{ t('details') }}</summary>
                    <small class="mono">{{ pt('sourceJob') }} · {{ row.job_id }}</small>
                    <small v-if="row.ground_dataset_name">{{ pt('dtmGround') }} · {{ row.ground_dataset_name }}</small>
                    <small v-if="row.ground_rmse_m != null">{{ pt('groundRmse') }} · {{ numberLabel(row.ground_rmse_m) }} m</small>
                    <small>{{ pt('revision') }} · {{ row.plot_revision }}</small
                    ><small>{{ pt('algorithmVersion') }} · {{ row.algorithm_version }}</small
                    ><small class="mono">SHA-256 · {{ row.input_sha256 }}</small>
                    <template v-if="row.trait.startsWith('semantic_') && row.model">
                      <small>{{ pt('rgb') }} · {{ row.dataset_id }}</small>
                      <small>{{ pt('modelVersion') }} · {{ row.model.id }} · v{{ row.model.version }}</small>
                      <small class="mono">{{ pt('onnxSha256') }} · {{ row.model.sha256 }}</small>
                    </template>
                    <small v-if="row.method_signature" class="mono">{{ pt('methodSignature') }} · {{ row.method_signature.slice(0, 12) }}</small>
                    <small
                      v-for="probability in row.class_probabilities"
                      :key="probability.class_id"
                      >{{ probability.label }} ·
                      {{ numberLabel(probability.probability * 100, 1) }}%</small
                    >
                    <small v-for="(count, label) in row.class_counts" :key="label"
                      >{{ label }} · {{ numberLabel(count, 0) }}</small
                    >
                  </details>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <footer class="ph-pagination">
          <span>{{ pt('total') }} {{ numberLabel(filtered.length, 0) }}</span
          ><button class="button small" :disabled="page === 0" @click="page--">
            {{ pt('previous') }}</button
          ><span>{{ page + 1 }} / {{ Math.max(1, Math.ceil(filtered.length / pageSize)) }}</span
          ><button
            class="button small"
            :disabled="(page + 1) * pageSize >= filtered.length"
            @click="page++"
          >
            {{ pt('next') }}
          </button>
        </footer>
      </section>
    </template>
    <YDialog v-model:open="qualityDialogOpen" :title="pt('qualityDetails')" width="480px" @close-auto-focus="restoreQualityFocus">
      <div v-if="qualityDetail" class="y-dialog-body quality-detail">
        <header class="quality-detail-context">
          <strong>{{ qualityDetail.plot_code }}</strong>
          <span>{{ qualityDetail.trait_label }}</span>
          <span class="muted">{{ qualityDetail.observed_at.slice(0, 10) }}</span>
        </header>
        <section v-for="group in qualityGroups" :key="group.kind">
          <h3>{{ pt(qualityGroupLabels[group.kind]) }} <span>{{ group.flags.length }}</span></h3>
          <ul><li v-for="(flag, index) in group.flags" :key="`${flag}:${index}`">{{ qcLabel(flag) }}</li></ul>
        </section>
      </div>
    </YDialog>
  </div>
</template>

<style scoped>
.ph-quality-column { width: 100px; white-space: nowrap; }
.ph-results-body > .ph-results-panel {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.ph-results-body > .ph-results-panel > * { flex-shrink: 0; }
.ph-results-body > .ph-results-panel > .ph-results-card {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.ph-results-body .ph-results-table { flex: 1; min-height: 0; max-height: none; }
.ph-results-card .ph-pagination { flex-shrink: 0; }
.quality-detail { display: grid; gap: 18px; }
.quality-detail-context { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.quality-detail-context strong { font-size: 12px; }
.quality-detail h3 { margin: 0 0 8px; font-size: 12px; }
.quality-detail h3 span { margin-left: 4px; color: var(--yz-muted); font-weight: normal; }
.quality-detail ul { margin: 0; padding-left: 18px; }
.quality-detail li { padding: 3px 0; overflow-wrap: anywhere; }
</style>
