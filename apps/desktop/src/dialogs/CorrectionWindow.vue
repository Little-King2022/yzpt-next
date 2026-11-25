<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { showErrorToast } from '../ui/errorToast'
import { transform } from 'ol/proj'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import { History } from '../app/history'
import { parsePoints, pointsCsv, pointColumns, type ControlPoint } from '../app/controlPoints'
import { ensureProjection } from '../app/pending'
import ToolFrame from './ToolFrame.vue'
import DatasetPicker from './controls/DatasetPicker.vue'
const store = useWorkbench()
const mode = computed(() =>
  store.dialog?.startsWith('correction:') ? store.dialog.slice(11) : null,
)
interface State {
  source: string[]
  reference: string[]
  output: string
  method: string
  points: ControlPoint[]
}
const initial = (): State => ({ source: [], reference: [], output: '', method: '', points: [] })
const state = ref<State>(initial()),
  selected = ref(''),
  side = ref<'src' | 'dst'>('src'),
  file = ref<HTMLInputElement>()
const loading = ref(true)
const version = ref(0),
  observation = ref(''),
  savedMode = ref('')
let history = new History<State>(initial()),
  generation = 0
let saves: Promise<unknown> = Promise.resolve()
function persist() {
  const path = { observation_id: observation.value, tool: savedMode.value }
  const body = { state: JSON.parse(JSON.stringify(state.value)) }
  saves = saves.then(() =>
    store.perform(async () => {
      unwrap(
        await api().PUT('/api/v1/tool-drafts/{observation_id}/{tool}', { params: { path }, body }),
      )
    }),
  )
}
const canUndo = computed(() => {
  void version.value
  return history.canUndo
})
const canRedo = computed(() => {
  void version.value
  return history.canRedo
})
const valid = computed(
  () =>
    state.value.source.length === 1 &&
    (mode.value === 'registration'
      ? state.value.reference.length === 1
      : !!state.value.output.trim()) &&
    state.value.points.every((point) =>
      pointColumns.slice(1).every((key) => Number.isFinite(Number(point[key]))),
    ),
)
watch(
  mode,
  async (value) => {
    const current = ++generation
    loading.value = true
    if (!value) return
    observation.value = store.observationId
    savedMode.value = value
    state.value = initial()
    selected.value = ''
    const result = await store.perform(async () =>
      unwrap(
        await api().GET('/api/v1/tool-drafts/{observation_id}/{tool}', {
          params: { path: { observation_id: observation.value, tool: value } },
        }),
      ),
    )
    if (current !== generation) return
    state.value = result?.state
      ? (result.state as unknown as State)
      : {
          ...initial(),
          source: store.activeDataset?.data.kind === 'raster' ? [store.datasetId] : [],
        }
    history = new History(JSON.parse(JSON.stringify(state.value)) as State)
    version.value++
    loading.value = false
  },
  { immediate: true },
)
watch(
  () => store.observationId,
  () => {
    if (mode.value) void close()
  },
)
function edited() {
  history.push(JSON.parse(JSON.stringify(state.value)) as State)
  version.value++
  persist()
}
function undo() {
  state.value = history.undo()
  version.value++
  persist()
}
function redo() {
  state.value = history.redo()
  version.value++
  persist()
}
function add() {
  const id = crypto.randomUUID()
  state.value.points.push({ id, src_x: 0, src_y: 0, dst_x: 0, dst_y: 0 })
  selected.value = id
  edited()
}
function clearPoints() {
  state.value.points = []
  selected.value = ''
  edited()
}
function remove() {
  state.value.points = state.value.points.filter((point) => point.id !== selected.value)
  selected.value = ''
  edited()
}
async function save() {
  await saves
  unwrap(
    await api().PUT('/api/v1/tool-drafts/{observation_id}/{tool}', {
      params: { path: { observation_id: observation.value, tool: savedMode.value } },
      body: { state: JSON.parse(JSON.stringify(state.value)) },
    }),
  )
  return true
}
async function close() {
  if (!(await store.perform(save))) return
  store.mapPick = null
  store.mapAction('select')
  store.dialog = null
}
onBeforeUnmount(() => {
  store.mapPick = null
})
async function chooseOutput() {
  const path = await window.yzpt.dialogs.save('tif')
  if (path) {
    state.value.output = path
    edited()
  }
}
function focus(point: ControlPoint) {
  selected.value = point.id
  const dataset = store.datasets.find(
    (item) => item.id === (side.value === 'src' ? state.value.source[0] : state.value.reference[0]),
  )
  const crs = dataset?.data.crs || 'EPSG:3857'
  void store.perform(async () => {
    await ensureProjection(crs)
    store.mapAction(
      'controlPoint',
      transform([point[`${side.value}_x`], point[`${side.value}_y`]], crs, 'EPSG:3857'),
    )
  })
}
async function pick() {
  const point = state.value.points.find((item) => item.id === selected.value)
  if (!point) return
  const dataset = store.datasets.find(
    (item) => item.id === (side.value === 'src' ? state.value.source[0] : state.value.reference[0]),
  )
  const crs = dataset?.data.crs || 'EPSG:3857'
  await ensureProjection(crs)
  store.openDocument('map')
  store.mapPick = {
    mode: 'point',
    accept: (coordinates) => {
      const value = transform(coordinates, 'EPSG:3857', crs)
      point[`${side.value}_x`] = value[0]
      point[`${side.value}_y`] = value[1]
      edited()
      store.mapPick = null
      store.mapAction('controlPoint', coordinates)
    },
  }
  store.mapAction('toolPoint')
}
async function importCsv(event: Event) {
  const input = event.target as HTMLInputElement
  try {
    if (input.files?.[0]) {
      state.value.points = parsePoints(await input.files[0].text())
      edited()
    }
  } catch {
    showErrorToast(t('invalidPointCsv'))
  }
  input.value = ''
}
function exportCsv() {
  const url = URL.createObjectURL(
    new Blob(['\uFEFF' + pointsCsv(state.value.points)], { type: 'text/csv;charset=utf-8' }),
  )
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'control-points.csv'
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
</script>
<template>
  <ToolFrame v-if="mode && !loading" :title="t(mode as TextKey)" stub @close="close">
    <h3>{{ t('sourceImage') }}</h3>
    <DatasetPicker v-model="state.source" @update:model-value="edited" />
    <template v-if="mode === 'registration'"
      ><h3>{{ t('referenceImage') }}</h3>
      <DatasetPicker v-model="state.reference" @update:model-value="edited"
    /></template>
    <label v-else class="field"
      ><span>{{ t('outputPath') }}</span>
      <div class="inline-control">
        <el-input v-model="state.output" :aria-label="t('outputPath')" @change="edited" /><button
          class="button"
          @click="store.perform(chooseOutput)"
        >
          {{ t('choose') }}
        </button>
      </div></label
    >
    <label v-if="mode === 'radiometric'" class="field"
      ><span>{{ t('correctionMethod') }}</span
      ><YSelect
        v-model="state.method"
        :options="[]"
        :aria-label="t('correctionMethod')"
        width="100%"
        @change="edited"
    /></label>
    <template v-else>
      <h3>{{ t('controlPoints') }}</h3>
      <div class="button-row">
        <button class="button" @click="add">{{ t('add') }}</button
        ><button class="button" :disabled="!selected" @click="remove">{{ t('remove') }}</button
        ><button class="button" :disabled="!state.points.length" @click="clearPoints">
          {{ t('clear') }}</button
        ><button class="button" @click="file?.click()">{{ t('import') }}</button
        ><button class="button" @click="exportCsv">{{ t('export') }}</button>
      </div>
      <input ref="file" type="file" accept=".csv" hidden @change="importCsv" />
      <div class="button-row">
        <YSelect
          v-model="side"
          :options="[
            { value: 'src', label: t('sourcePoint') },
            { value: 'dst', label: t('targetPoint') },
          ]"
          :aria-label="t('pointSide')"
          width="140px"
        /><button class="button" :disabled="!selected" @click="store.perform(pick)">
          {{ t('pickPoint') }}
        </button>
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
            @click="focus(point)"
          >
            <td>{{ index + 1 }}</td>
            <td v-for="key in pointColumns.slice(1)" :key="key">
              <input
                v-model.number="point[key]"
                type="number"
                step="any"
                :aria-label="`${t(('point_' + key) as TextKey)} ${index + 1}`"
                @change="edited"
              />
            </td>
          </tr>
        </tbody>
      </table>
    </template>
    <template #footer
      ><button class="button" :disabled="!valid" @click="store.perform(save)">
        {{ t('save') }}</button
      ><button class="button" :disabled="!canUndo" @click="undo">{{ t('undo') }}</button
      ><button class="button" :disabled="!canRedo" @click="redo">{{ t('redo') }}</button
      ><button class="button primary" disabled>{{ t('execute') }}</button
      ><button class="button" @click="close">{{ t('cancel') }}</button></template
    >
  </ToolFrame>
</template>
<style scoped>
.control-points input {
  width: 80px;
  background: var(--yz-panel);
  color: inherit;
  border: 1px solid var(--yz-border);
}
.control-points tr.active {
  outline: 1px solid var(--yz-accent);
}
</style>
