<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import YSelect from '../../ui/YSelect.vue'
import { useDialogLayer } from '../../ui/layers'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import type { components } from '../../api/schema'
import { mt, mtOr } from '../zh-CN'
import ProjectDatasetFields from './ProjectDatasetFields.vue'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ taskId: string; taskType: string }>()
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
type Schemas = components['schemas']
type Format = NonNullable<Schemas['DatasetImportRequest']['data_format']>
type GroupBy = 'image' | 'directory' | 'pattern'
type Source = 'localSource' | 'projectSource' | 'huggingface'
const sourceType = ref<Source>('localSource')
const path = ref(''),
  name = ref(''),
  format = ref<Format>('auto'),
  groupBy = ref<GroupBy>('directory'),
  pattern = ref(''),
  inspection = ref<components['schemas']['DatasetSourceInspection'] | null>(null),
  inspecting = ref(false),
  forAnnotation = ref(false),
  busy = ref(false)
const projectSource = ref<Pick<Schemas['DatasetInspectRequest'], 'path' | 'project'> | null>(null)
const repoId = ref('')
const revision = ref('main')
const config = ref('')
const sampleLimit = ref<number>()
const options = <T extends Parameters<typeof mt>[0]>(values: readonly T[]) =>
  values.map((value) => ({ value, label: mt(value) }))
const localFormats: Format[] = [
  'auto',
  'yolo',
  'coco',
  'mask_folder',
  'image_folder',
  'voc',
  'labelme',
  'cvat',
  'label_studio',
  'unlabeled',
]
let inspectionRequest = 0
let projectNameSuggestion = ''
const formats = computed(() =>
  (forAnnotation.value
    ? (['unlabeled'] as const)
    : props.taskType === 'image_classification'
      ? (['auto', 'image_folder', 'label_studio'] as const)
    : props.taskType === 'semantic_segmentation'
      ? (['auto', 'coco', 'mask_folder', 'labelme', 'cvat', 'label_studio'] as const)
      : localFormats.filter(
          (value) =>
            !['image_folder', 'unlabeled'].includes(value) &&
            (value !== 'voc' || props.taskType === 'object_detection'),
        )
  ).map((value) => ({ value, label: mt(value) })),
)
const groups = [
  { value: 'directory' as GroupBy, label: mt('group_directory') },
  { value: 'pattern' as GroupBy, label: mt('group_pattern') },
  { value: 'image' as GroupBy, label: mt('group_image') },
]
function invalidate() {
  inspectionRequest++
  inspection.value = null
  inspecting.value = false
}
function clearSource() {
  invalidate()
  path.value = name.value = pattern.value = ''
  format.value = 'auto'
  forAnnotation.value = false
  groupBy.value = 'directory'
  projectSource.value = null
  projectNameSuggestion = ''
}
watch(open, (value) => {
  if (!value) return invalidate()
  sourceType.value = 'localSource'
  clearSource()
  sampleLimit.value = undefined
  repoId.value = config.value = ''
  revision.value = 'main'
})
watch(sourceType, clearSource, { flush: 'sync' })
function suggestProjectName(value: string) {
  if (!name.value.trim() || name.value === projectNameSuggestion) name.value = value
  projectNameSuggestion = value
}
function changed(value: string) {
  path.value = value
  invalidate()
}
async function inspect(source: string, authorize: boolean) {
  const entered = source.trim()
  if (!entered) return
  const request = ++inspectionRequest
  inspecting.value = true
  inspection.value = null
  try {
    const granted = authorize
      ? await workbench.perform(() => window.yzpt.dialogs.authorizeDirectory(entered))
      : entered
    if (!granted) return
    if (request !== inspectionRequest) return
    path.value = granted
    if (!name.value) name.value = granted.split(/[\\/]/).filter(Boolean).at(-1) ?? ''
    const result =
      (await workbench.perform(() =>
        store.inspectDatasetSource({ task_id: props.taskId, path: granted, for_annotation: forAnnotation.value }),
      )) ?? null
    if (request !== inspectionRequest) return
    inspection.value = result
    if (result) {
      if (localFormats.includes(result.detected_format as Format))
        format.value = result.detected_format as Format
      groupBy.value = result.suggested_group_by
      pattern.value = result.suggested_group_pattern ?? ''
    }
  } finally {
    if (request === inspectionRequest) inspecting.value = false
  }
}
async function choose() {
  const selected = await window.yzpt.dialogs.open('source-directory')
  if (selected[0]) await inspect(selected[0], false)
}
async function inspectPastedPath() {
  await inspect(path.value, true)
}
const remoteSource = computed<Omit<Schemas['DatasetInspectRequest'], 'for_annotation'> | null>(() => {
  const task_id = props.taskId
  if (sourceType.value === 'huggingface' && repoId.value.trim() && revision.value.trim()) {
    return {
      task_id,
      hub: {
        repo_id: repoId.value.trim(),
        revision: revision.value.trim(),
        config: config.value.trim() || null,
        limit: sampleLimit.value,
      },
    }
  }
  return sourceType.value === 'projectSource' && projectSource.value
    ? { task_id, ...projectSource.value }
    : null
})
watch(remoteSource, (value, previous) => {
  if (value || previous) invalidate()
})
async function inspectRemote() {
  if (!remoteSource.value) return
  const body = remoteSource.value
  const request = ++inspectionRequest
  inspecting.value = true
  inspection.value = null
  try {
    const result = await workbench.perform(() =>
      store.inspectDatasetSource({ ...body, for_annotation: false }),
    )
    if (request !== inspectionRequest || !result) return
    inspection.value = result
    if (!name.value) name.value = body.hub?.repo_id.split('/').at(-1) ?? ''
  } finally {
    if (request === inspectionRequest) inspecting.value = false
  }
}
const valid = computed(
  () =>
    !!name.value.trim() &&
    inspection.value?.compatible === true &&
    (sourceType.value === 'localSource'
      ? !!path.value && (groupBy.value !== 'pattern' || !!pattern.value.trim())
      : !!remoteSource.value),
)
async function submit() {
  if (!valid.value || busy.value) return
  busy.value = true
  try {
    const source = remoteSource.value
    const body: Schemas['DatasetImportRequest'] = source
      ? {
          ...source,
          name: name.value.trim(),
          data_format: 'auto',
          group_by: 'image',
          hub:
            source.hub && inspection.value?.pinned_revision
              ? { ...source.hub, revision: inspection.value.pinned_revision }
              : source.hub,
        }
      : {
          task_id: props.taskId,
          path: path.value,
          name: name.value.trim(),
          data_format: format.value,
          group_by: groupBy.value,
          group_pattern: groupBy.value === 'pattern' ? pattern.value.trim() : null,
        }
    const job = await workbench.perform(() => store.importDataset(body))
    if (job) {
      ElMessage.success(mt('importSubmitted'))
      open.value = false
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog
    v-model="open"
    :z-index="layer"
    :close-on-press-escape="canCloseOnEscape"
    :title="mt('importDataset')"
    width="520px"
    append-to-body
    class="agent-dialog"
  >
    <el-form label-position="top" @submit.prevent="submit">
      <el-form-item :label="mt('sourceType')">
        <YSelect
          v-model="sourceType"
          :options="options(['localSource', 'projectSource', 'huggingface'] as const)"
          :aria-label="mt('sourceType')"
        />
      </el-form-item>
      <el-checkbox v-if="sourceType === 'localSource'" v-model="forAnnotation" @change="path && inspect(path, false)">{{ mt('unlabeled') }}</el-checkbox>
      <el-form-item v-if="sourceType === 'localSource'" :label="mt('sourceFolder')" required>
        <div class="path-row">
          <el-input :model-value="path" @update:model-value="changed" @change="inspectPastedPath" />
          <button type="button" class="button" :disabled="inspecting" @click="choose">
            <Icon name="folder_open" :size="15" />{{ mt('chooseFolder') }}
          </button>
        </div>
      </el-form-item>
      <ProjectDatasetFields
        v-else-if="sourceType === 'projectSource' && open"
        :task-type="taskType"
        @source="projectSource = $event"
        @suggest-name="suggestProjectName"
      />
      <template v-else>
        <div class="pair">
          <el-form-item :label="mt('hfDatasetId')" required
            ><el-input v-model="repoId"
          /></el-form-item>
          <el-form-item :label="mt('hfDatasetRevision')" required
            ><el-input v-model="revision"
          /></el-form-item>
          <el-form-item :label="mt('hfDatasetConfig')"><el-input v-model="config" /></el-form-item>
          <el-form-item :label="mt('hfDatasetLimit')">
            <el-input-number v-model="sampleLimit" :min="1" :max="200000" :step="100" />
          </el-form-item>
        </div>
      </template>
      <el-form-item v-if="sourceType !== 'localSource'">
        <button
          type="button"
          class="button"
          :disabled="!remoteSource || inspecting"
          @click="inspectRemote"
        >
          {{ mt('runSourceInspection') }}
        </button>
      </el-form-item>
      <section v-if="inspection" class="source-inspection" :aria-label="mt('sourceInspection')">
        <div class="inspection-facts">
          <span class="status-tag">{{ mtOr(inspection.detected_format) }}</span>
          <span v-if="inspection.image_count !== null"
            >{{ mt('images') }} {{ inspection.image_count }}</span
          >
          <span v-if="inspection.matched_pair_count !== null">
            {{ mt('matchedPairs') }} {{ inspection.matched_pair_count }}
          </span>
          <span v-else-if="sourceType === 'localSource'"
            >{{ mt('annotationFiles') }} {{ inspection.annotation_file_count }}</span
          >
          <span v-if="inspection.suggested_group_count"
            >{{ mt('groups') }} {{ inspection.suggested_group_count }}</span
          >
          <span v-if="inspection.source_splits?.length"
            >{{ mt('sourceSplits') }} {{ inspection.source_splits.join(' / ') }}</span
          >
          <span v-if="inspection.pinned_revision" :title="inspection.pinned_revision">
            {{ mt('hfResolvedRevision') }} {{ inspection.pinned_revision.slice(0, 10) }}
          </span>
          <span class="status-tag" :class="inspection.compatible ? 'succeeded' : 'failed'">
            {{ mt(inspection.compatible ? 'formatCompatible' : 'formatIncompatible') }}
          </span>
        </div>
        <div v-if="inspection.warnings?.length || (sourceType === 'localSource' && groupBy === 'directory' && (inspection.suggested_group_by !== 'directory' || inspection.source_splits?.length))" class="inspection-warnings">
          <span v-for="warning in inspection.warnings ?? []" :key="warning">{{ warning }}</span>
          <span v-if="sourceType === 'localSource' && groupBy === 'directory' && (inspection.suggested_group_by !== 'directory' || inspection.source_splits?.length)">
            {{ mt('directoryGroupRisk') }}
          </span>
        </div>
      </section>
      <el-form-item :label="mt('datasetName')" required>
        <el-input v-model="name" maxlength="80" />
      </el-form-item>
      <div v-if="sourceType === 'localSource'" class="pair">
        <el-form-item :label="mt('dataFormat')">
          <YSelect v-model="format" :options="formats" :aria-label="mt('dataFormat')" />
        </el-form-item>
        <el-form-item :label="mt('groupBy')">
          <YSelect v-model="groupBy" :options="groups" :aria-label="mt('groupBy')" />
        </el-form-item>
      </div>
      <el-form-item
        v-if="sourceType === 'localSource' && groupBy === 'pattern'"
        :label="mt('groupPattern')"
        required
      >
        <el-input v-model="pattern" :placeholder="mt('groupPatternPlaceholder')" maxlength="200" />
      </el-form-item>
    </el-form>
    <template #footer>
      <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
      <button type="button" class="button primary" :disabled="!valid || busy" @click="submit">
        {{ mt('importDataset') }}
      </button>
    </template>
  </el-dialog>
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
.source-inspection {
  display: grid;
  gap: 8px;
  margin: -2px 0 14px;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-md);
  background: var(--yz-hover);
}
.inspection-facts {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  color: var(--yz-text-secondary);
  font-size: var(--yz-fs-sm);
}
.inspection-warnings {
  display: grid;
  gap: 4px;
  color: var(--yz-warning);
  font-size: var(--yz-fs-sm);
}
</style>
