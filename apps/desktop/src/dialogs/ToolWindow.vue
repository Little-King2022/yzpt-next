<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { tools, defaults, validFields, type ToolId, type Parameters } from '../app/tools'
import { t, type TextKey } from '../app/i18n'
import ToolFrame from './ToolFrame.vue'
import DatasetPicker from './controls/DatasetPicker.vue'
import CrsPicker from './controls/CrsPicker.vue'
import BandList from './controls/BandList.vue'
import { defaultTargetCrs, resolutionUnit } from '../app/crs'
const store = useWorkbench()
const id = computed(() =>
  store.dialog?.startsWith('preprocess:') ? (store.dialog.slice(11) as ToolId) : null,
)
const definition = computed(() => (id.value ? tools[id.value] : null))
const selected = ref<string[]>([]),
  external = ref<string[]>([]),
  target = ref(''),
  name = ref(''),
  busy = ref(false)
const values = reactive<Record<string, any>>({})
const bands = reactive<Record<string, number[]>>({})
const scope = ref('all'),
  clipMode = ref('bbox'),
  maskPath = ref(''),
  fieldId = ref(''),
  vectorId = ref(''),
  sensorId = ref('')
const bbox = ref<number[] | null>(null)
const sourceObservation = ref('')
let pendingSubmission: { key: string; signature: string } | undefined
const firstDataset = computed(() => store.datasets.find((item) => item.id === selected.value[0]))
const unit = ref(''),
  defaultPending = ref(false),
  resolutionReady = ref(false)
let defaultGeneration = 0,
  resolutionGeneration = 0
const needsResolution = computed(
  () => !!id.value && ['reproject', 'standardize', 'resample', 'mosaic'].includes(id.value),
)
const valid = computed(
  () =>
    !!id.value &&
    (!needsResolution.value || (resolutionReady.value && !defaultPending.value)) &&
    validFields(id.value, values) &&
    selected.value.length + external.value.length > 0 &&
    selected.value.every((key) => !!bands[key]?.length) &&
    (scope.value !== 'selected' || store.selectedIds.length > 0) &&
    (id.value !== 'clip' ||
      (clipMode.value === 'bbox'
        ? !!bbox.value
        : clipMode.value === 'external'
          ? !!maskPath.value
          : clipMode.value === 'field'
            ? !!fieldId.value
            : clipMode.value === 'vector'
              ? !!vectorId.value
              : true)),
)
/** Active raster; for a selected plot_crop its source image; else the observation's first raster. */
function defaultInput() {
  const active = store.activeDataset
  const rasters = store.datasets.filter((item) => item.data.kind === 'raster')
  if (active?.data.kind === 'raster') return active
  const source = active?.data.kind === 'plot_crop' ? active.data.meta?.source_dataset_id : undefined
  return rasters.find((item) => item.id === source) || rasters[0]
}
watch(
  id,
  (value) => {
    pendingSubmission = undefined
    if (!value) return
    sourceObservation.value = store.observationId
    for (const key of Object.keys(values)) delete values[key]
    Object.assign(values, defaults(value))
    const input = defaultInput()
    if ('crs' in values) values.crs = input?.data.crs || 'EPSG:4326'
    selected.value = input ? [input.id] : []
    external.value = []
    target.value = store.observationId
    name.value = ''
    scope.value = 'all'
    bbox.value = null
    maskPath.value = ''
    clipMode.value = 'bbox'
    sensorId.value = ''
  },
  { immediate: true },
)
watch([id, () => selected.value[0]], async ([tool]) => {
  const generation = ++defaultGeneration
  defaultPending.value = false
  const source = firstDataset.value
  if (!source || (tool !== 'reproject' && tool !== 'standardize')) return
  values.crs = source.data.crs
  defaultPending.value = true
  try {
    await store.perform(async () => {
      const info = unwrap(
        await api().GET('/api/v1/crs/resolution', {
          params: { query: { dataset_id: source.id, crs: source.data.crs } },
        }),
      )
      const bbox = source.data.bbox
      const near =
        bbox?.length === 4 ? `${(bbox[0] + bbox[2]) / 2},${(bbox[1] + bbox[3]) / 2}` : undefined
      const options = info.geographic
        ? unwrap(await api().GET('/api/v1/crs', { params: { query: { near } } }))
        : []
      if (generation === defaultGeneration && values.crs === source.data.crs)
        values.crs = defaultTargetCrs(source.data.crs, info.geographic, options)
    })
  } finally {
    if (generation === defaultGeneration) defaultPending.value = false
  }
})
watch([id, () => selected.value[0], () => values.crs], async () => {
  const generation = ++resolutionGeneration
  resolutionReady.value = false
  unit.value = ''
  const source = firstDataset.value
  if (!needsResolution.value || !source) return
  await store.perform(async () => {
    const info = unwrap(
      await api().GET('/api/v1/crs/resolution', {
        params: { query: { dataset_id: source.id, crs: values.crs || source.data.crs } },
      }),
    )
    if (generation !== resolutionGeneration) return
    if ('resolution' in values) values.resolution = info.resolution
    unit.value = resolutionUnit(info.unit)
    resolutionReady.value = true
  })
})
watch(
  selected,
  (ids) => {
    for (const key of ids)
      if (!bands[key])
        bands[key] = Array.from(
          { length: store.datasets.find((item) => item.id === key)?.data.meta?.count || 0 },
          (_, i) => i + 1,
        )
  },
  { immediate: true },
)
watch(
  () => store.observationId,
  () => {
    if (id.value) close()
  },
)
function close() {
  store.mapPick = null
  store.mapAction('select')
  store.dialog = null
}
onBeforeUnmount(() => {
  store.mapPick = null
})
async function chooseDirectory(key: string) {
  const paths = await window.yzpt.dialogs.open('directory')
  if (paths[0]) values[key] = paths[0]
}
async function addExternal() {
  external.value = await window.yzpt.dialogs.open('raster', true)
}
async function chooseMask() {
  const paths = await window.yzpt.dialogs.open('vector')
  if (paths[0]) maskPath.value = paths[0]
}
function pickBounds() {
  store.openDocument('map')
  store.mapPick = {
    mode: 'bbox',
    accept: (coordinates) => {
      bbox.value = coordinates
      store.mapPick = null
      store.mapAction('select')
    },
  }
  store.mapAction('toolBbox')
}
async function submit() {
  if (!valid.value || !id.value) return
  busy.value = true
  try {
    await store.perform(async () => {
      const params: Record<string, unknown> = {
        ...values,
        tool: id.value,
        observation_id: sourceObservation.value,
        target_observation_id: target.value,
        name: name.value,
        inputs: [
          ...selected.value.map((key) => ({
            dataset_id: key,
            ...(id.value === 'stack' ? { bands: bands[key] } : {}),
          })),
          ...external.value.map((path) => ({ path })),
        ],
      }
      if (id.value === 'plot_split' || (id.value === 'clip' && clipMode.value === 'plots'))
        params.plot_ids = scope.value === 'selected' ? [...store.selectedIds] : null
      if (id.value === 'clip') {
        if (clipMode.value === 'bbox') {
          params.bbox = bbox.value
          params.bbox_crs = 'EPSG:3857'
        }
        if (clipMode.value === 'external') params.mask_path = maskPath.value
        if (clipMode.value === 'field') params.field_id = fieldId.value
        if (clipMode.value === 'vector') params.vector_dataset_id = vectorId.value
      }
      if (id.value === 'stack' && sensorId.value) params.sensor_profile_id = sensorId.value
      const body = { type: 'preprocess' as const, params: params as Parameters }
      const signature = JSON.stringify({ workspace: store.workspace.path, body })
      if (!pendingSubmission || pendingSubmission.signature !== signature)
        pendingSubmission = { key: crypto.randomUUID(), signature }
      unwrap(
        await api().POST('/api/v1/jobs', {
          body,
          headers: { 'Idempotency-Key': pendingSubmission.key },
        }),
      )
      pendingSubmission = undefined
      close()
    })
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <ToolFrame v-if="definition && id" :title="t(definition.title)" @close="close">
    <h3>{{ t('input') }}</h3>
    <DatasetPicker v-model="selected" :multiple="definition.multi" />
    <template v-if="id === 'convert'"
      ><button class="button" @click="store.perform(addExternal)">{{ t('externalFiles') }}</button>
      <div v-for="path in external" :key="path" class="mono small">{{ path }}</div></template
    >
    <template v-if="id === 'stack'"
      ><section v-for="key in selected" :key="key">
        <strong>{{ store.datasets.find((item) => item.id === key)?.name }}</strong
        ><BandList
          v-model="bands[key]"
          :count="store.datasets.find((item) => item.id === key)?.data.meta?.count || 0"
        />
      </section>
      <label class="field"
        ><span>{{ t('sensor') }}</span
        ><YSelect
          v-model="sensorId"
          clearable
          :options="store.sensors.map((sensor) => ({ value: sensor.id, label: sensor.name }))"
          :aria-label="t('sensor')"
          width="100%" /></label
    ></template>
    <h3>{{ t('parameters') }}</h3>
    <label v-for="field in definition.fields" :key="field.key" class="field"
      ><span
        >{{ t(field.label)
        }}<small v-if="field.key === 'resolution'" class="unit">{{ unit }}</small></span
      >
      <CrsPicker
        v-if="field.type === 'crs'"
        v-model="values[field.key]"
        :dataset-id="selected[0]"
      />
      <el-input-number
        v-else-if="field.type === 'number'"
        v-model="values[field.key]"
        :min="field.min"
        :aria-label="t(field.label)"
        :controls="false"
      />
      <el-switch
        v-else-if="field.type === 'boolean'"
        v-model="values[field.key]"
        :aria-label="t(field.label)"
      />
      <YSelect
        v-else-if="field.type === 'select'"
        v-model="values[field.key]"
        :options="
          (field.options || []).map((option) => ({
            value: option.value,
            label: t(option.label) || String(option.value),
          }))
        "
        :aria-label="t(field.label)"
        width="100%"
      />
      <div v-else-if="field.type === 'directory'" class="inline-control">
        <el-input v-model="values[field.key]" readonly :aria-label="t(field.label)" /><button
          class="button"
          @click="store.perform(() => chooseDirectory(field.key))"
        >
          {{ t('choose') }}
        </button>
      </div>
      <el-input v-else v-model="values[field.key]" :aria-label="t(field.label)" />
    </label>
    <template v-if="id === 'clip'"
      ><label class="field"
        ><span>{{ t('clipMode') }}</span
        ><YSelect
          v-model="clipMode"
          :options="
            ['bbox', 'plots', 'field', 'vector', 'external'].map((mode) => ({
              value: mode,
              label: t(('clip' + mode) as TextKey),
            }))
          "
          :aria-label="t('clipMode')"
          width="100%" /></label
      ><button v-if="clipMode === 'bbox'" class="button" @click="pickBounds">
        {{ t('pickBounds') }}
      </button>
      <div v-if="bbox && clipMode === 'bbox'" class="mono">
        {{ bbox.map((value) => value.toFixed(3)).join(', ') }}
      </div>
      <template v-if="clipMode === 'external'"
        ><button class="button" @click="store.perform(chooseMask)">{{ t('chooseMask') }}</button
        ><span class="mono">{{ maskPath }}</span></template
      ><YSelect
        v-if="clipMode === 'field'"
        v-model="fieldId"
        :options="store.fields.map((field) => ({ value: field.id, label: field.name }))"
        :aria-label="t('field')"
        width="100%"
      /><YSelect
        v-if="clipMode === 'vector'"
        v-model="vectorId"
        :options="
          store.datasets
            .filter((item) => item.data.kind === 'vector')
            .map((vector) => ({ value: vector.id, label: vector.name }))
        "
        :aria-label="t('vector')"
        width="100%"
    /></template>
    <label v-if="id === 'plot_split' || (id === 'clip' && clipMode === 'plots')" class="field"
      ><span>{{ t('scope') }}</span
      ><YSelect
        v-model="scope"
        :options="[
          { value: 'all', label: t('allPlots') },
          { value: 'selected', label: t('selectedPlots') },
        ]"
        :aria-label="t('scope')"
        width="100%"
    /></label>
    <h3>{{ t('output') }}</h3>
    <label class="field"
      ><span>{{ t('name') }}</span
      ><el-input v-model="name" :aria-label="t('name')"
    /></label>
    <label class="field"
      ><span>{{ t('targetObservation') }}</span
      ><YSelect
        v-model="target"
        :options="
          store.experimentObservations.map((observation) => ({
            value: observation.id,
            label: observation.name,
          }))
        "
        :aria-label="t('targetObservation')"
        width="100%"
    /></label>
    <template #footer
      ><button class="button" @click="close">{{ t('cancel') }}</button
      ><button class="button primary" :disabled="!valid || busy" @click="submit">
        {{ t('run') }}
      </button></template
    >
  </ToolFrame>
</template>
