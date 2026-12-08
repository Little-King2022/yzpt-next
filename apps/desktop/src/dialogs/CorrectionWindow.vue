<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { transform } from 'ol/proj'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { useWorkbench, type RecordView } from '../stores/workbench'
import { t, format, type TextKey } from '../app/i18n'
import { History } from '../app/history'
import { parsePoints, pointsCsv, pointColumns } from '../app/controlPoints'
import {
  completePoint,
  correctionParameters,
  initialDraft,
  requiredCalibrationInput,
  spatialResampling,
  restoreDraft,
  type CorrectionMode,
  type PointDraft,
} from '../app/corrections'
import { ensureProjection } from '../app/pending'
import { bandList } from '../map/raster'
import { showErrorToast } from '../ui/errorToast'
import YSelect from '../ui/YSelect.vue'
import ToolFrame from './ToolFrame.vue'
import DatasetPicker from './controls/DatasetPicker.vue'
import CrsPicker from './controls/CrsPicker.vue'
import RasterPointPicker from './controls/RasterPointPicker.vue'
import CalibrationParameters from './CalibrationParameters.vue'

const store = useWorkbench()
const mode = computed(() =>
  store.dialog?.startsWith('correction:') ? (store.dialog.slice(11) as CorrectionMode) : null,
)
const state = ref(initialDraft('geometric', ''))
const currentObservation = ref(''),
  loading = ref(true),
  busy = ref(false)
const selected = ref(''),
  side = ref<'src' | 'dst'>('src'),
  picking = ref(false),
  file = ref<HTMLInputElement>()
const historyVersion = ref(0)
let history = new History(initialDraft('geometric', '')),
  generation = 0
let saves: Promise<unknown> = Promise.resolve()
let submission: { signature: string; key: string } | undefined
const references = ref<RecordView[]>([])
const referenceObservations = computed(() =>
  store.observations.filter((item) => item.parent_id === store.experimentId),
)
const source = computed(() =>
  store.datasets.find((item) => item.id === state.value.source[0] && item.data.kind === 'raster'),
)
const referenceOptions = computed(() =>
  (state.value.referenceObservation === currentObservation.value
    ? store.datasets
    : references.value
  ).filter((item) => item.data.kind === 'raster' && item.id !== source.value?.id),
)
const reference = computed(() =>
  referenceOptions.value.find((item) => item.id === state.value.reference[0]),
)
const header = ref<components['schemas']['CalibrationHeader']>()
watch([() => source.value?.id, mode, loading], async ([id, value, isLoading], _, cleanup) => {
  header.value = undefined
  if (isLoading || typeof id !== 'string' || (value !== 'radiometric' && value !== 'atmospheric'))
    return
  let active = true
  cleanup(() => {
    active = false
  })
  const result = await store.perform(async () =>
    unwrap(
      await api().GET('/api/v1/datasets/{identifier}/calibration-header', {
        params: { path: { identifier: id } },
      }),
    ),
  )
  if (active && result) {
    header.value = result
    if (
      value === 'atmospheric' &&
      !state.value.inputQuantity &&
      (result.physical_quantity === 'radiance' || result.physical_quantity === 'toa_reflectance')
    ) {
      state.value.inputQuantity = result.physical_quantity
      state.value.method = result.physical_quantity === 'radiance' ? 'sixs_coefficients' : 'dos1'
    }
  }
})
const bands = computed(() =>
  spatial.value
    ? bandList(source.value)
    : (header.value?.bands || [])
        .filter((item) => item.colorinterp !== 'alpha')
        .map((item) => ({
          index: item.index,
          name:
            bandList(source.value).find((b) => b.index === item.index)?.name ||
            item.name ||
            `B${item.index}`,
        })),
)
const spatial = computed(() => mode.value === 'geometric' || mode.value === 'registration')
const resampling = computed(() => spatialResampling(source.value?.data.meta?.data_role))
const invalidResampling = computed(
  () => spatial.value && !resampling.value.includes(state.value.resampling),
)
const targetCrs = computed(() =>
  mode.value === 'registration' ? reference.value?.data.crs : state.value.crs,
)
const pickCrs = computed(() => (side.value === 'src' ? source.value?.data.crs : targetCrs.value))
const pickDataset = computed(() => (side.value === 'src' ? source.value : reference.value))
const quantityConflict = computed(() => {
  if (!mode.value || !header.value) return null
  const required = requiredCalibrationInput(mode.value, state.value.method)
  if (!required || header.value.supported_inputs.includes(required)) return null
  if (
    mode.value === 'radiometric' &&
    ['surface_reflectance', 'toa_reflectance', 'radiance'].includes(
      header.value.physical_quantity || '',
    )
  )
    return t('inputAlreadyCalibrated')
  return t('inputQuantityMismatch')
})
const params = computed(() =>
  mode.value && !quantityConflict.value && !invalidResampling.value
    ? correctionParameters(
        mode.value,
        state.value,
        currentObservation.value,
        bands.value.length,
        !!reference.value,
      )
    : null,
)
const canUndo = computed(() => {
  void historyVersion.value
  return history.canUndo
})
const canRedo = computed(() => {
  void historyVersion.value
  return history.canRedo
})
function snapshot() {
  return JSON.parse(JSON.stringify(state.value))
}
function persist() {
  const tool = mode.value
  if (!tool || loading.value) return saves
  const workspace = store.workspace.path
  const path = { observation_id: currentObservation.value, tool },
    body = { state: snapshot() }
  saves = saves.then(() =>
    store.perform(async () => {
      if (workspace !== store.workspace.path) return
      return unwrap(
        await api().PUT('/api/v1/tool-drafts/{observation_id}/{tool}', { params: { path }, body }),
      )
    }),
  )
  return saves
}
function edited() {
  history.push(snapshot())
  historyVersion.value++
  void persist()
}
function stopPick() {
  picking.value = false
  if (store.mapPick?.mode === 'point') {
    store.mapPick = null
    store.mapAction('select')
  }
}
function methodChanged() {
  stopPick()
  edited()
}
function restore(redo: boolean) {
  stopPick()
  state.value = redo ? history.redo() : history.undo()
  if (!state.value.points.some((point) => point.id === selected.value))
    selected.value = state.value.points.at(-1)?.id || ''
  historyVersion.value++
  void persist()
}
watch(
  mode,
  async (value) => {
    const turn = ++generation
    stopPick()
    submission = undefined
    busy.value = false
    loading.value = true
    if (!value) return
    const obs = store.observationId
    currentObservation.value = obs
    selected.value = ''
    side.value = 'src'
    await saves
    if (generation !== turn) return
    const result = await store.perform(async () =>
      unwrap(
        await api().GET('/api/v1/tool-drafts/{observation_id}/{tool}', {
          params: { path: { observation_id: obs, tool: value } },
        }),
      ),
    )
    if (turn !== generation) return
    if (result === undefined) {
      store.dialog = null
      return
    }
    const chosen =
      store.activeDataset?.data.kind === 'raster'
        ? store.activeDataset
        : store.datasets.find((r) => r.data.kind === 'raster')
    state.value = restoreDraft(
      initialDraft(value, obs, chosen && { id: chosen.id, crs: chosen.data.crs }),
      result?.state,
    )
    history = new History(snapshot())
    historyVersion.value++
    loading.value = false
  },
  { immediate: true },
)
watch(
  [() => state.value.referenceObservation, mode, loading],
  async ([obs, tool, isLoading], _, cleanup) => {
    references.value = []
    if (
      tool !== 'registration' ||
      isLoading ||
      typeof obs !== 'string' ||
      !obs ||
      obs === currentObservation.value
    )
      return
    let active = true
    cleanup(() => {
      active = false
    })
    const records = await store.perform(async () =>
      unwrap(await api().GET('/api/v1/datasets', { params: { query: { observation_id: obs } } })),
    )
    if (active && records) references.value = records
  },
)
watch([() => store.observationId, () => store.workspace.path], () => {
  if (mode.value) store.dialog = null
})
onBeforeUnmount(stopPick)
function selectSource(ids: string[]) {
  if (state.value.source[0] === ids[0]) return
  const chosen = store.datasets.find((item) => item.id === ids[0])
  if (!chosen || !mode.value) return
  stopPick()
  const defaults = initialDraft(mode.value, currentObservation.value, {
    id: chosen.id,
    crs: chosen.data.crs,
  })
  state.value = {
    ...defaults,
    name: state.value.name,
    referenceObservation: state.value.referenceObservation,
    reference: ids[0] === state.value.reference[0] ? [] : state.value.reference,
  }
  selected.value = ''
  edited()
}
function referenceChanged(id: string, observation = false) {
  stopPick()
  if (observation) {
    state.value.referenceObservation = id
    state.value.reference = []
  } else state.value.reference = [id]
  for (const p of state.value.points) {
    p.dst_x = ''
    p.dst_y = ''
  }
  edited()
}
async function changeCrs(value: string) {
  const before = state.value.crs,
    turn = generation
  if (!before || before === value) return
  await ensureProjection(value)
  await ensureProjection(before)
  if (generation !== turn || state.value.crs !== before) return
  const projected = state.value.points.map((point) => {
    if (typeof point.dst_x !== 'number' || typeof point.dst_y !== 'number')
      return { ...point, dst_x: '' as const, dst_y: '' as const }
    const [dst_x, dst_y] = transform([point.dst_x, point.dst_y], before, value)
    if (!Number.isFinite(dst_x) || !Number.isFinite(dst_y)) throw new Error(t('invalidPointCsv'))
    return { ...point, dst_x, dst_y }
  })
  stopPick()
  state.value.points = projected
  state.value.crs = value
  state.value.resolution = ''
  edited()
}
function add() {
  const id = crypto.randomUUID()
  state.value.points.push({ id, src_x: '', src_y: '', dst_x: '', dst_y: '' })
  stopPick()
  selected.value = id
  edited()
}
function remove(all = false) {
  state.value.points = all ? [] : state.value.points.filter((p) => p.id !== selected.value)
  stopPick()
  selected.value = ''
  edited()
}
function selectPoint(p: PointDraft) {
  if (selected.value !== p.id) stopPick()
  selected.value = p.id
}
async function acceptPick(coordinates: number[]) {
  const point = state.value.points.find((p) => p.id === selected.value)
  const crs = pickCrs.value,
    currentSide = side.value,
    turn = generation
  if (!point || !crs) return
  await ensureProjection(crs)
  if (
    generation !== turn ||
    !picking.value ||
    point.id !== selected.value ||
    crs !== pickCrs.value ||
    side.value !== currentSide
  )
    return
  const [x, y] = transform(coordinates, 'EPSG:3857', crs)
  if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error(t('invalidPointCsv'))
  point[`${currentSide}_x`] = x
  point[`${currentSide}_y`] = y
  stopPick()
  edited()
}
function pick() {
  if (picking.value) {
    stopPick()
    return
  }
  if (!pickCrs.value || !selected.value) return
  picking.value = true
  if (!pickDataset.value && mode.value === 'geometric' && side.value === 'dst') {
    store.openDocument('map')
    store.mapPick = {
      mode: 'point',
      accept: (coords) => void store.perform(() => acceptPick(coords)),
    }
    store.mapAction('toolPoint')
  }
}
async function importCsv(event: Event) {
  const input = event.target as HTMLInputElement,
    turn = generation
  try {
    if (input.files?.[0]) {
      const points = parsePoints(await input.files[0].text())
      if (turn === generation) {
        stopPick()
        state.value.points = points
        selected.value = points[0]?.id || ''
        edited()
      }
    }
  } catch {
    showErrorToast(t('invalidPointCsv'))
  }
  input.value = ''
}
function exportCsv() {
  const points = state.value.points
  if (!points.every(completePoint)) return
  const url = URL.createObjectURL(
    new Blob(['\uFEFF' + pointsCsv(points)], { type: 'text/csv;charset=utf-8' }),
  )
  const a = document.createElement('a')
  a.href = url
  a.download = 'control-points.csv'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function close() {
  if (busy.value) return
  const turn = generation
  if ((await persist()) && turn === generation) store.dialog = null
}
async function run() {
  const parameters = params.value,
    turn = generation
  if (!parameters || busy.value) return
  busy.value = true
  try {
    await store.perform(async () => {
      // Draft inputs remain editable while their pending save is in flight.
      const body: components['schemas']['Request'] = JSON.parse(
        JSON.stringify({ type: 'preprocess', params: parameters }),
      )
      const signature = JSON.stringify([store.workspace.path, body])
      if (!submission || submission.signature !== signature)
        submission = { signature, key: crypto.randomUUID() }
      if (!(await persist()) || turn !== generation) return
      unwrap(
        await api().POST('/api/v1/jobs', { body, headers: { 'Idempotency-Key': submission.key } }),
      )
      if (turn === generation) {
        ElMessage.success(format('correctionQueued', t(parameters.tool as TextKey)))
        store.dialog = null
      }
    })
  } finally {
    if (turn === generation) busy.value = false
  }
}
</script>
<template>
  <ToolFrame v-if="mode && !loading" :title="t(mode)" @close="close">
    <h3>{{ t('sourceImage') }}</h3>
    <DatasetPicker :model-value="state.source" @update:model-value="selectSource" />
    <template v-if="mode === 'registration'">
      <label class="field"
        ><span>{{ t('referenceObservation') }}</span
        ><YSelect
          :model-value="state.referenceObservation"
          :options="referenceObservations.map((item) => ({ value: item.id, label: item.name }))"
          :aria-label="t('referenceObservation')"
          @update:model-value="(id) => referenceChanged(id, true)"
      /></label>
      <label class="field"
        ><span>{{ t('referenceImage') }}</span
        ><YSelect
          :model-value="state.reference[0]"
          :options="referenceOptions.map((item) => ({ value: item.id, label: item.name }))"
          :aria-label="t('referenceImage')"
          @update:model-value="(id) => referenceChanged(id)"
      /></label>
    </template>
    <CalibrationParameters
      v-if="mode === 'radiometric' || mode === 'atmospheric'"
      v-model="state"
      :mode="mode"
      :bands="bands"
      :header="header"
      @edited="edited"
    />
    <div v-if="quantityConflict" role="alert">{{ quantityConflict }}</div>
    <template v-if="spatial">
      <label v-if="mode === 'registration'" class="field"
        ><span>{{ t('correctionMethod') }}</span>
        <YSelect
          v-model="state.method"
          :options="['affine', 'automatic'].map((value) => ({ value, label: t(value as TextKey) }))"
          :aria-label="t('correctionMethod')"
          @change="methodChanged"
      /></label>
      <template v-if="mode === 'geometric'">
        <label class="field"
          ><span>{{ t('crs') }}</span
          ><CrsPicker
            :model-value="state.crs"
            :dataset-id="source?.id"
            @update:model-value="(value) => store.perform(() => changeCrs(value))"
        /></label>
        <label class="field"
          ><span>{{ t('affineResolution') }}</span
          ><input
            v-model.number="state.resolution"
            type="number"
            min="0"
            step="any"
            :aria-label="t('affineResolution')"
            :placeholder="t('autoResolution')"
            @change="edited"
        /></label>
      </template>
      <label class="field"
        ><span>{{ t('resampling') }}</span
        ><YSelect
          v-model="state.resampling"
          :options="
            resampling.map((value) => ({
              value,
              label: t(value === 'mode' ? 'categoricalMode' : value),
            }))
          "
          :aria-label="t('resampling')"
          @change="edited"
      /></label>
      <div v-if="invalidResampling" role="alert">{{ t('maskResamplingRequired') }}</div>
      <template v-if="state.method !== 'automatic'">
        <h3>
          {{ t('controlPoints') }} <small>{{ t('controlPointMinimum') }}</small>
        </h3>
        <div class="crs-pair">
          <span :title="source?.data.crs"
            >{{ t('sourcePoint') }} · {{ source?.data.crs || '—' }}</span
          >
          <span :title="targetCrs">{{ t('targetPoint') }} · {{ targetCrs || '—' }}</span>
        </div>
        <div class="button-row">
          <button class="button" @click="add">{{ t('add') }}</button
          ><button class="button" :disabled="!selected" @click="remove()">{{ t('remove') }}</button>
          <button class="button" :disabled="!state.points.length" @click="remove(true)">
            {{ t('clear') }}
          </button>
          <button class="button" @click="file?.click()">{{ t('import') }}</button
          ><button
            class="button"
            :disabled="!state.points.length || !state.points.every(completePoint)"
            @click="exportCsv"
          >
            {{ t('export') }}
          </button>
          <input ref="file" type="file" accept=".csv" hidden @change="importCsv" />
        </div>
        <table class="data-table control-points">
          <thead>
            <tr>
              <th v-for="key in pointColumns" :key="key">{{ t(('point_' + key) as TextKey) }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(point, index) in state.points"
              :key="point.id"
              :class="{ active: selected === point.id }"
              @click="selectPoint(point)"
            >
              <th scope="row">{{ index + 1 }}</th>
              <td v-for="key in ['src_x', 'src_y', 'dst_x', 'dst_y'] as const" :key="key">
                <input
                  v-model.number="point[key]"
                  type="number"
                  step="any"
                  :aria-label="`${t(('point_' + key) as TextKey)} ${index + 1}`"
                  @focus="selectPoint(point)"
                  @change="edited"
                />
              </td>
            </tr>
          </tbody>
        </table>
        <div class="button-row">
          <YSelect
            v-model="side"
            :options="[
              { value: 'src', label: t('sourcePoint') },
              { value: 'dst', label: t('targetPoint') },
            ]"
            :aria-label="t('pointSide')"
            width="140px"
            @change="stopPick"
          />
          <button
            class="button"
            :disabled="!selected || !pickCrs"
            :aria-pressed="picking"
            @click="pick"
          >
            {{ t('pickPoint') }}
          </button>
        </div>
        <RasterPointPicker
          v-if="picking && pickDataset"
          :key="pickDataset.id"
          :dataset="pickDataset"
          :points="state.points"
          :side="side"
          :selected="selected"
          @pick="(coords) => store.perform(() => acceptPick(coords))"
        />
      </template>
    </template>
    <label class="field"
      ><span>{{ t('outputRasterName') }}</span
      ><el-input
        v-model="state.name"
        :aria-label="t('outputRasterName')"
        :placeholder="t(mode)"
        @change="edited"
    /></label>
    <template #footer>
      <button class="button" :disabled="busy" @click="persist">{{ t('save') }}</button>
      <button class="button" :disabled="busy || !canUndo" @click="restore(false)">
        {{ t('undo') }}</button
      ><button class="button" :disabled="busy || !canRedo" @click="restore(true)">
        {{ t('redo') }}
      </button>
      <button class="button primary" :disabled="busy || !params" @click="run">
        {{ t('execute') }}</button
      ><button class="button" :disabled="busy" @click="close">{{ t('cancel') }}</button>
    </template>
  </ToolFrame>
</template>
<style scoped>
.control-points {
  table-layout: fixed;
  width: 100%;
}
.control-points th:first-child {
  width: 36px;
}
input[type='number'] {
  min-width: 0;
  width: 100%;
  box-sizing: border-box;
  background: var(--yz-panel);
  color: inherit;
  border: 1px solid var(--yz-border);
  padding: 4px;
  border-radius: var(--yz-radius-sm);
}
.control-points tr.active {
  outline: 1px solid var(--yz-accent);
  outline-offset: -1px;
}
.crs-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.crs-pair span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.crs-pair span,
h3 small {
  font-weight: normal;
  font-size: 12px;
  color: var(--yz-muted);
}
</style>
