<script setup lang="ts">
import { computed, nextTick, onActivated, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../app/Icon.vue'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import type { components } from '../api/schema'
import YSelect from '../ui/YSelect.vue'
import YNumber from '../ui/YNumber.vue'
import { useWorkbench } from '../stores/workbench'
import { usePhenotyping, type Algorithm } from './data'
import { pt } from './zh-CN'
import { usePhenotypeView } from './state'
import { openWorkflowEntity } from './workflow-ui'
import { wf } from './workflow-i18n'
import ElevationMetadata from './ElevationMetadata.vue'

const props = defineProps<{ heightMode?: boolean }>()
const content = ref<HTMLElement>()
const workbench = useWorkbench(),
  data = usePhenotyping(),
  view = usePhenotypeView()
const selected = ref<string[]>([])
const inputs = reactive<Record<string, string>>({})
const algorithms = ref<Algorithm['id'][]>(props.heightMode ? ['plant_height'] : ['coverage', 'exg'])
const bandMaps = reactive<Record<string, Record<string, number>>>({})
const threshold = ref(0),
  shadow = ref(0),
  minPixels = ref(10),
  zonalBand = ref(1)
const detectionModel = ref('panicle-yolo-detect-v1'),
  confidence = ref(0.1),
  iou = ref(0.5)
const detectionModels = computed(() => workbench.models.filter((item) =>
  item.available && (item.task === 'panicle_detection' || item.task === 'object_detection'))
  .map((item) => ({ value: item.id, label: item.name, hint: `${item.family ?? item.architecture} · v${item.version}` })))
const selectedDetectionModel = computed(() => workbench.models.find((item) => item.id === detectionModel.value))
const selectedDetectionMetric = computed(() =>
  (selectedDetectionModel.value?.evaluation?.metrics as Record<string, number> | undefined)?.map50)
onMounted(() => {
  void workbench.perform(async () => {
    await workbench.loadModels()
    const state = unwrap(await api().GET('/api/v1/cv/models/defaults'))
    const tracked = state.defaults['legacy:tiller_count']
    if (tracked && detectionModels.value.some((item) => item.value === tracked)) detectionModel.value = tracked
  })
})
const expression = ref(''),
  expressionName = ref(pt('customMetric')),
  expressionUnit = ref('1'),
  formulaSource = ref('')
const scope = ref('all'),
  recipeId = ref(''),
  busy = ref(false),
  submitted = ref(false)
const recipeName = ref(''),
  recipeJob = ref(''),
  savingRecipe = ref(false)
const preflight = ref<components['schemas']['ReadinessItem'][]>([])
const previewSignature = ref('')
const batchId = ref('')
const pendingKey = ref('')
const useSavedBoundary = ref(false)
const selectedRecipe = computed(() => data.recipes.find((recipe) => recipe.id === recipeId.value))
const ground = reactive<Record<string, string>>({})
const terrain = computed(() => Object.values(data.datasets).flat().filter(row => row.data.meta?.data_role === 'dtm'))
const heightRequest = computed(() => props.heightMode || (selectedRecipe.value?.params.algorithms as string[] | undefined)?.includes('plant_height'))
function rasters(id: string) {
  const rows = data.datasets[id] || []
  return heightRequest.value ? rows.filter(row => row.data.meta?.data_role === 'dsm' && row.data.role !== 'derived') : rows
}
const heightDates = computed(() => data.observations.filter(obs => rasters(obs.id).length).map(obs => obs.id))
function sourceDate(name: string, observedAt: unknown) {
  const date = String(observedAt || '').slice(0, 10)
  return name.includes(date) ? '' : date
}
function resetContentScroll() {
  if (content.value) content.value.scrollTop = 0
}
onActivated(resetContentScroll)
watch(() => [view.analysisId, workbench.experimentId], async () => {
  await nextTick()
  resetContentScroll()
})
function groundChoice(id: string) {
  const recipeMethod = selectedRecipe.value?.params.ground_method
  if (recipeMethod === 'fit' || (ground[id] === 'fit' && !recipeMethod)) return 'fit'
  if (terrain.value.some(row => row.id === ground[id])) return ground[id]
  const local = terrain.value.filter(row => row.parent_id === id)
  const choices = local.length ? local : terrain.value
  if (choices.length === 1) return choices[0].id
  return !choices.length && !recipeMethod ? 'fit' : ''
}
watch(() => [view.tab, view.analysisId], () => {
  if (!props.heightMode && view.tab === 'measure' && view.analysisId) recipeId.value = view.analysisId
}, { immediate: true })
const requiredBands = computed(
  () =>
    selectedRecipe.value?.required_bands || [
      ...new Set(
        data.algorithms
          .filter((algorithm) => algorithms.value.includes(algorithm.id))
          .flatMap((algorithm) => algorithm.required_bands),
      ),
    ],
)
const bandLabels: Record<string, string> = {
  red: pt('red'),
  green: pt('green'),
  blue: pt('blue'),
  nir: pt('nir'),
  rededge: pt('redEdge'),
}
const recipeOptions = computed(() => [
  { value: '', label: pt('newRecipe') },
  ...data.recipes.map((recipe) => ({ value: recipe.id, label: recipe.name })),
])
const sourceJobs = computed(() => [
  ...new Map(
    data.measurements.map((row) => [
      row.job_id,
      {
        value: row.job_id,
        label: `${row.observed_at.slice(0, 10)} · ${workbench.datasets.find((item) => item.id === row.dataset_id)?.name || row.job_id.slice(0, 8)}`,
      },
    ]),
  ).values(),
])
const canCompute = computed(
  () =>
    selected.value.length > 0 &&
    !!workbench.experimentId &&
    selected.value.every((id) => !!inputs[id]) &&
    (!heightRequest.value || selected.value.every(id => !!groundChoice(id))) &&
    (recipeId.value || algorithms.value.length > 0) &&
    (!!recipeId.value ||
      !algorithms.value.includes('band_math') ||
      (!!expression.value.trim() && !!expressionName.value.trim())) &&
    (scope.value !== 'selected' ||
      (selected.value.length === 1 &&
        selected.value[0] === workbench.observationId &&
        workbench.selectedIds.length > 0)) &&
    !busy.value &&
    (!workbench.dirty || !selected.value.includes(workbench.observationId) || useSavedBoundary.value) &&
    !submitted.value,
)
const signature = computed(() =>
  JSON.stringify({
    selected: selected.value,
    inputs, ground, elevationRevisions: heightRequest.value ? Object.values(data.datasets).flat().map(row => row.updated_at) : [],
    algorithms: algorithms.value,
    bandMaps,
    threshold: threshold.value,
    shadow: shadow.value,
    minPixels: minPixels.value,
    zonalBand: zonalBand.value,
    detectionModel: detectionModel.value,
    confidence: confidence.value,
    iou: iou.value,
    expression: expression.value,
    expressionName: expressionName.value,
    expressionUnit: expressionUnit.value,
    formulaSource: formulaSource.value,
    scope: scope.value,
    plots: scope.value === 'selected' ? workbench.selectedIds : [],
    recipe: recipeId.value,
  }),
)
watch(signature, () => {
  submitted.value = false
  preflight.value = []
  previewSignature.value = ''
  pendingKey.value = ''
})
watch(recipeId, () => {
  for (const id of Object.keys(bandMaps)) delete bandMaps[id]
})
watch(
  () => `${workbench.workspace.path}:${workbench.experimentId}`,
  () => {
    selected.value = workbench.observationId ? [workbench.observationId] : []
    scope.value = 'all'
    batchId.value = ''
    useSavedBoundary.value = false
    for (const key of Object.keys(inputs)) delete inputs[key]
    for (const key of Object.keys(ground)) delete ground[key]
    for (const key of Object.keys(bandMaps)) delete bandMaps[key]
  },
  { immediate: true },
)
watch(() => workbench.observationId, (id) => {
  useSavedBoundary.value = false
  if (!selected.value.length && id) selected.value = [id]
})
watch(() => workbench.collection.revision, () => {
  previewSignature.value = ''
  preflight.value = []
})
watch(
  () => [data.datasets, heightRequest.value, recipeId.value],
  () => {
    for (const observationId of Object.keys(data.datasets)) {
      const records = rasters(observationId)
      if (inputs[observationId] && records.some((record) => record.id === inputs[observationId]))
        continue
      const active =
        observationId === workbench.observationId
          ? records.find((record) => record.id === workbench.datasetId)
          : undefined
      inputs[observationId] = active?.id || (records.length === 1 ? records[0].id : '')
    }
  },
  { immediate: true, deep: true },
)
function toggleObservation(id: string) {
  selected.value = selected.value.includes(id)
    ? selected.value.filter((value) => value !== id)
    : [...selected.value, id]
}
async function importElevation(observationId: string) {
  const boundPath = workbench.workspace.path
  const paths = await window.yzpt.dialogs.open('raster', true)
  if (workbench.workspace.path === boundPath) await workbench.importPaths(paths, 'raster', observationId)
}
function toggleAlgorithm(id: Algorithm['id']) {
  if (id === 'plant_height') { view.show('height'); return }
  algorithms.value = algorithms.value.includes(id)
    ? algorithms.value.filter((value) => value !== id)
    : [...algorithms.value, id]
}
async function submit() {
  if (!canCompute.value) return
  busy.value = true
  const boundPath = workbench.workspace.path
  const boundSignature = signature.value
  const jobs = selected.value.map((observationId) => ({
    observationId,
    datasetId: inputs[observationId],
  }))
  const boundRecipe = recipeId.value
  const plots = scope.value === 'selected' ? [...workbench.selectedIds] : undefined
  const params = {
    algorithms: [...algorithms.value],
    plot_ids: plots,
    threshold: threshold.value,
    shadow_threshold: shadow.value,
    min_valid_pixels: minPixels.value,
    zonal_band: zonalBand.value,
    detection_model_id: detectionModel.value,
    detection_confidence: confidence.value,
    detection_iou: iou.value,
    expression: expression.value,
    expression_name: expressionName.value,
    expression_unit: expressionUnit.value,
    formula_source: formulaSource.value,
    name: '',
  }
  try {
    await workbench.perform(async () => {
      const items = jobs.map(({ observationId, datasetId }) => ({
        observation_id: observationId, dataset_id: datasetId, ...params,
        ground_method: heightRequest.value && groundChoice(observationId) !== 'fit' ? 'dtm' as const : 'fit' as const,
        dtm_dataset_id: heightRequest.value && groundChoice(observationId) !== 'fit' ? groundChoice(observationId) : null,
        band_map: Object.fromEntries(Object.entries(bandMaps[datasetId] || {}).filter(([, value]) => value > 0)),
      }))
      const body: components['schemas']['BatchRequest'] = {
        experiment_id: workbench.experimentId, recipe_id: boundRecipe || null, items,
      }
      if (previewSignature.value !== boundSignature) {
        const result = unwrap(await api().POST('/api/v1/workflow/batch/preflight', { body }))
        if (boundPath === workbench.workspace.path && boundSignature === signature.value) {
          preflight.value = result
          previewSignature.value = boundSignature
        }
        return
      }
      if (!pendingKey.value) pendingKey.value = crypto.randomUUID()
      const result = unwrap(await api().POST('/api/v1/workflow/batch', {
        body: { ...body, tokens: Object.fromEntries(preflight.value.filter((row) => row.token)
          .map((row) => [row.observation_id, row.token!])) },
        params: { header: { 'idempotency-key': pendingKey.value } },
      }))
      if (boundPath !== workbench.workspace.path || boundSignature !== signature.value) return
      batchId.value = result.id
      submitted.value = true
      pendingKey.value = ''
    })
  } finally {
    busy.value = false
  }
}
function setBand(dataset: string, role: string, value: number) {
  if (!bandMaps[dataset]) bandMaps[dataset] = {}
  bandMaps[dataset][role] = value
}
function bandOptions(observation: string) {
  const source = data.datasets[observation]?.find((row) => row.id === inputs[observation])
  return [{ value: 0, label: pt('auto') },
    ...Array.from({ length: Number(source?.data.meta?.count || 0) }, (_, index) => ({
      value: index + 1, label: String(index + 1),
    }))]
}
async function saveRecipe() {
  if (!recipeJob.value || !recipeName.value.trim()) return
  savingRecipe.value = true
  try {
    await workbench.perform(async () => {
      await data.saveRecipe(recipeJob.value, recipeName.value.trim())
      recipeName.value = ''
      ElMessage.success(pt('recipeSaved'))
    })
  } finally {
    savingRecipe.value = false
  }
}
</script>
<template>
  <div class="ph-calculation">
    <div ref="content" class="ph-calculation-content">
    <div class="ph-compute-layout">
    <div class="ph-compute-main">
      <section class="ph-card ph-compute-section">
        <header>
          <Icon name="image_multiple" :size="15" />
          <h2>{{ pt('datasets') }}</h2>
          <button v-if="heightMode" class="button small" :disabled="busy || !heightDates.length" @click="selected = [...heightDates]">{{ pt('selectDsmDates') }}</button>
        </header>
        <div class="ph-card-content">
          <div v-if="!data.observations.length" class="ph-empty">
            <Icon name="camera" :size="30" /><strong>{{ pt('noObservations') }}</strong>
          </div>
          <div v-for="observation in data.observations" :key="observation.id" class="ph-source-row ph-compute-source">
            <label class="ph-check ph-compute-observation"
              ><input
                type="checkbox"
                :checked="selected.includes(observation.id)"
                :disabled="busy"
                @change="toggleObservation(observation.id)"
              /><span class="ph-compute-observation-name"><strong>{{ observation.name }}</strong>
                <small v-if="sourceDate(observation.name, observation.data.observed_at) || (heightRequest && observation.data.growth_stage)">{{ sourceDate(observation.name, observation.data.observed_at) }} {{ heightRequest ? observation.data.growth_stage : '' }}</small>
              </span></label
            >
            <YSelect
              v-if="selected.includes(observation.id)"
              v-model="inputs[observation.id]"
              :options="
                rasters(observation.id).map((record) => ({
                  value: record.id,
                  label: record.name,
                  badge: record.data.meta?.data_role === 'rgb' ? 'RGB' : record.data.meta?.data_role === 'dsm' ? 'DSM' : undefined,
                  hint: `${record.data.meta?.count || 0} B`,
                }))
              "
              :placeholder="pt('noDataset')"
              :aria-label="`${observation.name} · ${pt('datasets')}`"
              :disabled="busy"
              width="100%"
            />
            <button v-if="heightMode && selected.includes(observation.id)" class="button small ph-compute-import"
              :disabled="busy" @click="workbench.perform(() => importElevation(observation.id))">
              <Icon name="image_add" :size="14" />{{ t('importRaster') }}
            </button>
            <label v-if="heightRequest && selected.includes(observation.id)" class="ph-field ph-compute-ground">
              <span>{{ pt('groundReference') }}</span>
              <select v-if="selectedRecipe?.params.ground_method !== 'fit'" :value="groundChoice(observation.id)" :disabled="busy"
                @change="ground[observation.id] = ($event.target as HTMLSelectElement).value">
                <option value="" disabled>—</option>
                <option v-if="!selectedRecipe" value="fit">{{ pt('fitGround') }}</option>
                <option v-for="dtm in terrain" :key="dtm.id" :value="dtm.id">{{ data.observations.find(obs => obs.id === dtm.parent_id)?.name }} · {{ dtm.name }}</option>
              </select><span v-else>{{ pt('fitGround') }}</span>
            </label>
          </div>
          <ElevationMetadata v-if="heightRequest" />
        </div>
      </section>
      <section v-if="!heightMode" class="ph-card ph-compute-section">
        <header>
          <Icon name="beaker" :size="15" />
          <h2>{{ pt('algorithms') }}</h2>
        </header>
        <div class="ph-card-content ph-stack">
          <label class="ph-field"
            ><span>{{ pt('recipe') }}</span
            ><YSelect
              v-model="recipeId"
              :options="recipeOptions"
              :disabled="busy"
              :aria-label="pt('recipe')"
              width="100%"
          /></label>
          <template v-if="!selectedRecipe">
            <div class="ph-algorithms">
              <label
                v-for="algorithm in data.algorithms"
                :key="algorithm.id"
                class="ph-algorithm"
                :class="{ selected: algorithms.includes(algorithm.id), unavailable: !algorithm.available }"
              >
                <span class="ph-check"
                  ><input
                    type="checkbox"
                    :checked="algorithms.includes(algorithm.id)"
                    :disabled="!algorithm.available || busy"
                    @change="toggleAlgorithm(algorithm.id)"
                  />{{ algorithm.name }}</span
                >
                <span class="ph-algorithm-meta"
                  ><span>{{ algorithm.unit || '—' }}</span
                  ><span>{{
                    algorithm.required_bands.map((band) => band.toUpperCase()).join(' / ')
                  }}</span></span
                >
              </label>
            </div>
            <details
              v-for="algorithm in data.algorithms.filter((item) => algorithms.includes(item.id))"
              :key="algorithm.id"
              class="ph-formula"
            >
              <summary>{{ algorithm.name }} · v{{ algorithm.version }}</summary>
              <code>{{ algorithm.formula }}</code>
            </details>
          </template>
          <details v-else class="ph-formula">
            <summary>{{ pt('parameters') }} · v{{ selectedRecipe.version }}</summary>
            <code>{{ JSON.stringify(selectedRecipe.params, null, 2) }}</code>
          </details>
        </div>
      </section>
    </div>
    <div class="ph-compute-parameters">
      <section class="ph-card ph-compute-section">
        <header>
          <Icon name="settings" :size="15" />
          <h2>{{ pt('parameters') }}</h2>
        </header>
        <div class="ph-card-content ph-stack">
          <label class="ph-field"
            ><span>{{ pt('scope') }}</span
            ><YSelect
              v-model="scope"
              :options="[
                { value: 'all', label: pt('allPlots') },
                {
                  value: 'selected',
                  label: `${pt('selectedPlots')} · ${workbench.selectedIds.length}`,
                  disabled:
                    selected.length !== 1 ||
                    selected[0] !== workbench.observationId ||
                    !workbench.selectedIds.length,
                },
              ]"
              :aria-label="pt('scope')"
              :disabled="busy"
              width="100%"
          /></label>
          <template v-if="!selectedRecipe">
            <template v-if="algorithms.includes('band_math')">
              <label class="ph-field"
                ><span>{{ pt('expression') }}</span
                ><input
                  v-model="expression"
                  type="text"
                  maxlength="1024"
                  placeholder="(b4-b3)/(b4+b3)"
                  :aria-label="pt('expression')"
                  :disabled="busy"
              /></label>
              <div class="ph-field-row">
                <label class="ph-field"
                  ><span>{{ pt('expressionName') }}</span
                  ><input
                    v-model="expressionName"
                    type="text"
                    maxlength="80"
                    :aria-label="pt('expressionName')"
                    :disabled="busy" /></label
                ><label class="ph-field"
                  ><span>{{ pt('expressionUnit') }}</span
                  ><input
                    v-model="expressionUnit"
                    type="text"
                    maxlength="40"
                    :aria-label="pt('expressionUnit')"
                    :disabled="busy"
                /></label>
              </div>
              <details class="ph-formula">
                <summary>{{ pt('formulaSource') }}</summary>
                <label class="ph-field" style="margin-top: 10px"
                  ><input
                    v-model="formulaSource"
                    type="text"
                    maxlength="2000"
                    :aria-label="pt('formulaSource')"
                    :disabled="busy"
                /></label>
              </details>
              <span v-if="!formulaSource.trim()" class="ph-quality warning">{{
                pt('custom_formula_unvalidated')
              }}</span>
            </template>
            <template v-if="algorithms.includes('panicle_count')">
              <label class="ph-field"><span>{{ pt('detectionModel') }}</span>
                <YSelect v-model="detectionModel" :options="detectionModels" :aria-label="pt('detectionModel')" :disabled="busy" width="100%" />
              </label>
              <div v-if="selectedDetectionModel" class="ph-quality">
                {{ selectedDetectionModel.family ?? selectedDetectionModel.architecture }} · v{{ selectedDetectionModel.version }}
                <template v-if="selectedDetectionModel.evaluation?.metrics"> · mAP50 {{ selectedDetectionMetric ?? '—' }}</template>
              </div>
              <div class="ph-field-row">
                <label class="ph-field"
                  ><span>{{ pt('confidence') }}</span
                  ><YNumber
                    v-model="confidence"
                    :min="0.01"
                    :max="1"
                    :step="0.01"
                    :disabled="busy"
                    :aria-label="pt('confidence')"
                    width="100%" /></label
                ><label class="ph-field"
                  ><span>{{ pt('iou') }}</span
                  ><YNumber
                    v-model="iou"
                    :min="0.01"
                    :max="1"
                    :step="0.01"
                    :disabled="busy"
                    :aria-label="pt('iou')"
                    width="100%"
                /></label>
              </div>
              <span class="ph-quality warning">{{ pt('agricultural_accuracy_unverified') }}</span>
            </template>
            <label v-if="algorithms.includes('coverage')" class="ph-field"
              ><span>{{ pt('threshold') }}</span
              ><YNumber
                v-model="threshold"
                :min="-1"
                :max="2"
                :step="0.01"
                :aria-label="pt('threshold')"
                :disabled="busy"
                width="100%"
            /></label>
            <div class="ph-field-row">
              <label v-if="!heightMode" class="ph-field"
                ><span>{{ pt('shadow') }}</span
                ><YNumber
                  v-model="shadow"
                  :min="0"
                  :step="1"
                  :aria-label="pt('shadow')"
                  :disabled="busy"
                  width="100%" /></label
              ><label class="ph-field"
                ><span>{{ pt('minPixels') }}</span
                ><YNumber
                  v-model="minPixels"
                  :min="1"
                  :step="1"
                  :aria-label="pt('minPixels')"
                  :disabled="busy"
                  width="100%"
              /></label>
            </div>
            <label v-if="algorithms.includes('zonal_stats')" class="ph-field"
              ><span>{{ pt('zonalBand') }}</span
              ><YNumber
                v-model="zonalBand"
                :min="1"
                :max="256"
                :aria-label="pt('zonalBand')"
                :disabled="busy"
                width="100%"
            /></label>
          </template>
          <details v-if="requiredBands.length" class="ph-formula">
            <summary>{{ pt('bandMapping') }}</summary>
            <div v-for="id in selected.filter((item) => inputs[item])" :key="id" class="ph-stack" style="margin-top: 12px">
              <strong>{{ data.observations.find((row) => row.id === id)?.name }}</strong>
              <label v-for="band in requiredBands" :key="band" class="ph-field"
                ><span>{{ bandLabels[band] || band }}</span
                ><YSelect
                  :model-value="bandMaps[inputs[id]]?.[band] || 0"
                  :options="bandOptions(id)"
                  @update:model-value="setBand(inputs[id], band, Number($event))"
                  :placeholder="pt('auto')"
                  :aria-label="bandLabels[band] || band"
                  :disabled="busy"
                  width="100%"
              /></label>
            </div>
          </details>
        </div>
      </section>
      <details v-if="!heightMode && sourceJobs.length" class="ph-compute-save">
        <summary>
          <Icon name="book" :size="15" />
          <span>{{ pt('saveRecipe') }}</span>
          <Icon name="chevron_down" :size="12" />
        </summary>
        <div class="ph-card-content ph-stack">
          <label class="ph-field"
            ><span>{{ pt('sourceJob') }}</span
            ><YSelect
              v-model="recipeJob"
              :options="sourceJobs"
              :aria-label="pt('sourceJob')"
              :disabled="savingRecipe"
              width="100%"
          /></label>
          <label class="ph-field"
            ><span>{{ pt('recipeName') }}</span
            ><input v-model="recipeName" type="text" maxlength="120" :aria-label="pt('recipeName')" :disabled="savingRecipe"
          /></label>
          <button
            class="button ph-submit"
            :disabled="!recipeJob || !recipeName.trim() || savingRecipe"
            @click="saveRecipe"
          >
            <Icon name="save" :size="14" />{{ pt('saveRecipe') }}
          </button>
        </div>
      </details>
    </div>
    </div>
    </div>
    <footer class="ph-calculation-footer">
      <div v-if="workbench.dirty && selected.includes(workbench.observationId)" class="wf-actions ph-compute-boundary">
        <label class="ph-check"><input v-model="useSavedBoundary" type="checkbox" />{{ wf.savedBoundary }} · {{ workbench.collection.revision }}</label>
        <button class="button small" @click="workbench.perform(() => workbench.savePlots())">{{ wf.saveBoundary }}</button>
      </div>
      <details v-if="preflight.length" class="ph-compute-readiness" :open="preflight.some((item) => item.state !== 'ready')">
        <summary>
          <Icon :name="preflight.every((item) => item.state === 'ready') ? 'checkmark_circle' : 'warning'" :size="14" />
          <span>{{ wf.preview }}</span>
          <span>{{ preflight.filter((item) => item.state === 'ready').length }} / {{ preflight.length }} {{ wf.ready }}</span>
          <Icon name="chevron_down" :size="12" />
        </summary>
        <div class="ph-compute-readiness-list">
          <div v-for="item in preflight" :key="item.observation_id" class="ph-compute-readiness-row">
            <strong>{{ data.observations.find((row) => row.id === item.observation_id)?.name }}</strong>
            <span>{{ item.reason || (item.state === 'ready' ? wf.ready : item.state === 'blocked' ? wf.blocked : wf.needsReview) }}</span>
            <small v-if="item.plot_revision !== null">{{ wf.scopeRevision }} {{ item.plot_revision }}</small>
            <small>{{ item.available }} / {{ item.expected }}</small>
          </div>
        </div>
      </details>
      <div class="ph-calculation-actions">
        <div class="ph-compute-summary">
          <span><strong>{{ selected.length }}</strong> {{ pt('observations') }}</span>
          <span v-if="selectedRecipe">{{ selectedRecipe.name }}</span>
          <span v-else><strong>{{ algorithms.length }}</strong> {{ pt('algorithms') }}</span>
        </div>
        <button v-if="batchId" class="button" :class="{ primary: submitted }"
          @click="openWorkflowEntity('measurement_batch', batchId)">
          <Icon name="task_list_square_ltr" :size="15" />{{ wf.batch }}
        </button>
        <button v-if="!submitted" class="button primary ph-compute-submit"
          :disabled="!canCompute || (!!preflight.length && preflight.every((row) => row.state === 'blocked'))"
          @click="submit">
          <Icon :name="busy ? 'arrow_sync' : 'beaker'" :size="16" />{{
            previewSignature !== signature ? wf.preview : busy ? pt('computing') : pt('compute')
          }}
        </button>
      </div>
    </footer>
  </div>
</template>
