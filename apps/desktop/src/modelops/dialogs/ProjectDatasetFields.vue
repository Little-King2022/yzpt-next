<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import Icon from '../../app/Icon.vue'
import type { components } from '../../api/schema'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import YSelect from '../../ui/YSelect.vue'
import { mt } from '../zh-CN'

type Schemas = components['schemas']
type Selection = { path: string; project: Schemas['ProjectDatasetSource'] }
defineProps<{ taskType: string }>()
const emit = defineEmits<{ source: [value: Selection | null]; suggestName: [name: string] }>()
const store = useModelops()
const workbench = useWorkbench()
const path = ref('')
const loading = ref(false)
let catalogRequest = 0
const options = <T extends Parameters<typeof mt>[0]>(values: readonly T[]) =>
  values.map((value) => ({ value, label: mt(value) }))
const project = ref<Schemas['ProjectSourceCatalog'] | null>(null)
const observationId = ref('')
const rasterId = ref('')
const mode = ref<NonNullable<Schemas['ProjectDatasetSource']['mode']>>('plot_crop')
const tileExtent = ref<NonNullable<Schemas['ProjectDatasetSource']['tile_extent']>>('plots')
const tileSize = ref<number | undefined>(640)
const tileOverlap = ref<number | undefined>(128)
const buffer = ref<number | undefined>(0)
const targetGsd = ref<number>()
const classAttribute = ref('')
const detectionRun = ref('')
const observation = computed(() =>
  project.value?.observations.find((item) => item.id === observationId.value),
)
const raster = computed(() => observation.value?.rasters.find((item) => item.id === rasterId.value))
const availableProjects = computed(() =>
  [...new Set([workbench.workspace.path, ...workbench.recent].filter((x): x is string => !!x))].map(
    (value) => ({
      value,
      label: value.split(/[\\/]/).filter(Boolean).at(-1) ?? value,
      hint: value,
    }),
  ),
)
const noLabelOption = { value: '', label: mt('noSourceLabels') }
onBeforeUnmount(() => {
  catalogRequest++
})
watch(
  observationId,
  () => {
    rasterId.value = observation.value?.rasters.length === 1 ? observation.value.rasters[0].id : ''
    classAttribute.value = ''
    detectionRun.value = ''
  },
  { flush: 'sync' },
)
watch(rasterId, () => (detectionRun.value = ''), { flush: 'sync' })
async function loadProject(selected: string, authorize: boolean) {
  if (!selected) return
  const request = ++catalogRequest
  loading.value = true
  project.value = null
  observationId.value = ''
  try {
    const granted = authorize
      ? await workbench.perform(() => window.yzpt.dialogs.authorizeDirectory(selected))
      : selected
    if (!granted || request !== catalogRequest) return
    path.value = granted
    const result = await workbench.perform(() => store.projectDatasetSource(granted))
    if (request !== catalogRequest || !result) return
    const available = result.observations.filter((item) => item.rasters.length)
    project.value = result
    observationId.value = available.length === 1 ? available[0].id : ''
  } finally {
    if (request === catalogRequest) loading.value = false
  }
}
async function chooseProject() {
  const selected = await window.yzpt.dialogs.open('source-directory')
  if (selected[0]) await loadProject(selected[0], false)
}
const selection = computed<Selection | null>(() => {
  if (!path.value || !observation.value || !raster.value) return null
  const crop = mode.value === 'plot_crop'
  if (
    !crop &&
    (tileSize.value === undefined ||
      tileOverlap.value === undefined ||
      tileOverlap.value >= tileSize.value)
  )
    return null
  return {
    path: path.value,
    project: {
      observation_id: observation.value.id,
      raster_id: raster.value.id,
      mode: mode.value,
      buffer_m: crop ? (buffer.value ?? 0) : 0,
      target_gsd_m: crop ? targetGsd.value : undefined,
      class_attribute: crop ? classAttribute.value || null : null,
      detection_run_id: detectionRun.value || null,
      tile_extent: tileExtent.value,
      tile_size: tileSize.value ?? 640,
      overlap: tileOverlap.value ?? 128,
    },
  }
})

const suggestedName = computed(() => {
  if (!observation.value) return ''
  const suffix = ` ${mt(mode.value)}`
  return observation.value.name.slice(0, 80 - suffix.length).trimEnd() + suffix
})
watch(selection, (value) => emit('source', value), { immediate: true })
watch(suggestedName, (value) => emit('suggestName', value))
const currentPath = workbench.workspace.path
if (currentPath) void loadProject(currentPath, true)
</script>

<template>
  <el-form-item :label="mt('projectFolder')" required>
    <div class="path-row">
      <YSelect
        :model-value="path || undefined"
        :options="
          path && !availableProjects.some((item) => item.value === path)
            ? [{ value: path, label: project?.name ?? path }, ...availableProjects]
            : availableProjects
        "
        :aria-label="mt('projectFolder')"
        @update:model-value="loadProject($event, true)"
      />
      <button type="button" class="button" :disabled="loading" @click="chooseProject">
        <Icon name="folder_open" :size="15" />{{ mt('chooseProject') }}
      </button>
    </div>
  </el-form-item>
  <div class="pair">
    <el-form-item :label="mt('observationSource')" required>
      <YSelect
        v-model="observationId"
        :disabled="!project"
        :options="
          (project?.observations ?? []).map((item) => ({
            value: item.id,
            label: item.name,
            hint: [item.experiment, item.date].filter(Boolean).join(' · '),
            disabled: !item.rasters.length,
          }))
        "
        :aria-label="mt('observationSource')"
      />
    </el-form-item>
    <el-form-item :label="mt('rgbRasterSource')" required>
      <YSelect
        v-model="rasterId"
        :disabled="!observation"
        :options="
          (observation?.rasters ?? []).map((item) => ({ value: item.id, label: item.name }))
        "
        :aria-label="mt('rgbRasterSource')"
      />
    </el-form-item>
  </div>
  <el-form-item :label="mt('projectDerivation')">
    <YSelect
      v-model="mode"
      :options="options(['plot_crop', 'orthomosaic_tiles'] as const)"
      :aria-label="mt('projectDerivation')"
    />
  </el-form-item>
  <template v-if="mode === 'plot_crop'">
    <div class="pair">
      <el-form-item :label="mt('cropBuffer')">
        <el-input-number v-model="buffer" :min="0" :max="1000" :step="0.1" />
      </el-form-item>
      <el-form-item :label="mt('targetGsd')">
        <el-input-number v-model="targetGsd" :min="0.0001" :max="100" :step="0.01" />
      </el-form-item>
    </div>
    <el-form-item v-if="taskType === 'image_classification'" :label="mt('plotAttribute')">
      <YSelect
        v-model="classAttribute"
        :options="[
          noLabelOption,
          ...(observation?.attributes ?? []).map((value) => ({ value, label: value })),
        ]"
        :aria-label="mt('plotAttribute')"
      />
    </el-form-item>
  </template>
  <template v-else>
    <el-form-item :label="mt('tileExtent')">
      <YSelect
        v-model="tileExtent"
        :options="[
          { value: 'plots', label: mt('tilePlots') },
          { value: 'raster', label: mt('tileRaster') },
        ]"
        :aria-label="mt('tileExtent')"
      />
    </el-form-item>
    <div class="pair">
      <el-form-item :label="mt('tileSize')">
        <el-input-number v-model="tileSize" :min="32" :max="4096" :step="32" />
      </el-form-item>
      <el-form-item :label="mt('tileOverlap')">
        <el-input-number
          v-model="tileOverlap"
          :min="0"
          :max="Math.max(0, (tileSize ?? 4096) - 1)"
        />
      </el-form-item>
    </div>
  </template>
  <el-form-item v-if="taskType === 'object_detection'" :label="mt('detectionSource')">
    <YSelect
      v-model="detectionRun"
      :options="[
        noLabelOption,
        ...(raster?.detection_runs ?? []).map((item) => ({
          value: item.id,
          label: item.name,
        })),
      ]"
      :aria-label="mt('detectionSource')"
    />
  </el-form-item>
</template>

<style scoped>
.path-row {
  display: flex;
  gap: 8px;
  width: 100%;
}
.path-row > :first-child {
  flex: 1;
  min-width: 0;
}
.path-row .button {
  flex-shrink: 0;
}
.pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
</style>
