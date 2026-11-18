<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSelect from '../ui/YSelect.vue'
import { useWorkbench } from '../stores/workbench'
import { usePhenotyping, traitChoices, traitKey, type Measurement } from './data'
import { numberLabel, pt, qcLabel } from './zh-CN'
import { downloadCsv } from './export'
import { usePhenotypeView } from './state'
import { useAgentic } from '../agentic/workspace'
import { useWorkbenchMode } from '../stores/mode'
import FrozenBoundary from './FrozenBoundary.vue'

const data = usePhenotyping(),
  workbench = useWorkbench(),
  view = usePhenotypeView()
const query = ref(''),
  trait = ref(''),
  observation = ref(''),
  quality = ref('all'),
  page = ref(0)
const pageSize = 75
const jobRows = ref<Measurement[]>([])
const rows = computed(() => view.evidence
  ? (view.evidence.jobId ? jobRows.value : view.evidence.rows)
  : data.measurements)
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
  () => new Set(filtered.value.map((row) => `${row.observation_id}:${row.plot_id}`)).size,
)
const flagged = computed(() => filtered.value.filter((row) => row.qc.length).length)
const observationOptions = computed(() => [
  { value: '', label: pt('observations') },
  ...data.observations.map((record) => ({ value: record.id, label: record.name })),
])
const traitOptions = computed(() => [{ value: '', label: pt('traits') }, ...traitChoices(rows.value)])
watch([query, trait, observation, quality, rows], () => {
  page.value = 0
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
async function thematicMap() {
  const observationId = observation.value
  if (!trait.value || !observationId) return
  const rows = filtered.value.filter(
    (row) => row.observation_id === observationId && traitKey(row) === trait.value,
  )
  if (!rows.length || !(await workbench.switchObservation(observationId))) return
  if (workbench.dirty || rows.some((row) => row.plot_revision !== workbench.collection.revision ||
      row.qc.includes('source_deleted'))) throw new Error(pt('historicalSource'))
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
    await window.yzpt.shell.show(`${workbench.workspace.path}\\${file.replaceAll('/', '\\')}`)
}
</script>
<template>
  <div class="ph-stack">
    <div v-if="view.evidence" class="ph-result-toolbar">
      <strong>{{ pt('frozenEvidence') }}</strong>
      <span v-if="view.evidence.sourceUnavailable" class="ph-quality warning">{{ pt('sourceUnavailable') }}</span>
      <button v-for="file in view.evidence.files" :key="file" class="button small"
        @click="workbench.perform(() => reveal(file))">{{ file.split('/').at(-1) }}</button>
      <button class="button small ph-spacer" @click="view.evidence = null">{{ t('close') }}</button>
    </div>
    <FrozenBoundary v-if="view.evidence?.plotSnapshot" :snapshot="view.evidence.plotSnapshot" />
    <div class="ph-stat-grid">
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
      ><button v-if="!view.evidence" class="button primary" @click="view.show('measure')">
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
          :disabled="!!view.evidence || !trait || !observation"
          @click="workbench.perform(thematicMap)"
        >
          <Icon name="map" :size="14" />{{ pt('openMap') }}
        </button>
        <button class="button ph-spacer" :disabled="!filtered.length" @click="exportCsv">
          <Icon name="document_arrow_down" :size="14" />{{ pt('exportCsv') }}
        </button>
      </div>
      <section class="ph-card">
        <div v-if="!filtered.length" class="ph-empty">
          <Icon name="search" :size="30" /><strong>{{ pt('noSelection') }}</strong>
        </div>
        <div v-else class="ph-table-scroll">
          <table class="ph-table">
            <thead>
              <tr>
                <th>{{ pt('plotCode') }}</th>
                <th>{{ pt('traits') }}</th>
                <th class="numeric">{{ pt('value') }}</th>
                <th>{{ pt('unit') }}</th>
                <th class="numeric">{{ pt('effectiveSamples') }}</th>
                <th>{{ pt('quality') }}</th>
                <th>{{ pt('source') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in visible" :key="row.id">
                <td>
                  <button
                    class="ph-plot-link mono"
                    :aria-label="`${pt('locate')} ${row.plot_code}`"
                    :disabled="!!view.evidence || row.qc.includes('stale_geometry') || row.qc.includes('source_deleted')"
                    @click="workbench.perform(() => locate(row))"
                  >
                    {{ row.plot_code }}</button
                  ><small>{{
                    String(row.plot_properties?.variety || '') ||
                    observationName(row.observation_id)
                  }}</small>
                </td>
                <td>
                  {{ row.trait_label }}<small>{{ row.observed_at.slice(0, 10) }}</small>
                </td>
                <td class="numeric">{{ row.value_text || numberLabel(row.value) }}</td>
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
                <td>
                  <span v-if="row.qc.length" class="ph-quality warning"
                    ><Icon name="warning" :size="11" />{{ row.qc.map(qcLabel).join(' · ') }}</span
                  ><span
                    v-else-if="row.value === null && !row.value_text"
                    class="ph-quality missing"
                    >{{ pt('missing') }}</span
                  ><span v-else class="ph-quality"
                    ><Icon name="checkmark" :size="11" />{{ pt('passed') }}</span
                  >
                </td>
                <td>
                  <details>
                    <summary class="mono">{{ row.job_id.slice(0, 8) }}</summary>
                    <small>{{ pt('revision') }} · {{ row.plot_revision }}</small
                    ><small>{{ pt('algorithmVersion') }} · {{ row.algorithm_version }}</small
                    ><small class="mono">SHA-256 · {{ row.input_sha256 }}</small>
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
  </div>
</template>
