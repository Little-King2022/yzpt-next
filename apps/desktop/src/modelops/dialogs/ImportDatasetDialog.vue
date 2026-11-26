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

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ taskId: string; taskType: string }>()
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
type Format = 'auto' | 'yolo' | 'coco' | 'mask_folder' | 'image_folder'
type GroupBy = 'image' | 'directory' | 'pattern'
const path = ref(''),
  name = ref(''),
  format = ref<Format>('auto'),
  groupBy = ref<GroupBy>('directory'),
  pattern = ref(''),
  inspection = ref<components['schemas']['DatasetSourceInspection'] | null>(null),
  inspecting = ref(false),
  busy = ref(false)
let inspectionRequest = 0
const formats = computed(() =>
  (props.taskType === 'image_classification'
    ? (['auto', 'image_folder'] as const)
    : props.taskType === 'semantic_segmentation'
      ? (['auto', 'coco', 'mask_folder'] as const)
      : (['auto', 'yolo', 'coco', 'mask_folder'] as const)
  ).map((value) => ({ value, label: mt(value) })),
)
const groups = [
  { value: 'directory' as GroupBy, label: mt('group_directory') },
  { value: 'pattern' as GroupBy, label: mt('group_pattern') },
  { value: 'image' as GroupBy, label: mt('group_image') },
]
watch(open, (value) => {
  if (value) {
    path.value = name.value = pattern.value = ''
    format.value = 'auto'
    groupBy.value = 'directory'
    inspection.value = null
  }
})
function changed(value: string) {
  path.value = value
  inspection.value = null
  inspectionRequest++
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
        store.inspectDatasetSource({ task_id: props.taskId, path: granted }),
      )) ?? null
    if (request !== inspectionRequest) return
    inspection.value = result
    if (result) {
      format.value = result.detected_format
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
const valid = computed(
  () =>
    !!path.value &&
    !!name.value.trim() &&
    inspection.value?.compatible === true &&
    (groupBy.value !== 'pattern' || !!pattern.value.trim()),
)
async function submit() {
  if (!valid.value || busy.value) return
  busy.value = true
  try {
    const job = await workbench.perform(() =>
      store.importDataset({
        task_id: props.taskId,
        path: path.value,
        name: name.value.trim(),
        data_format: format.value,
        group_by: groupBy.value,
        group_pattern: groupBy.value === 'pattern' ? pattern.value.trim() : null,
      }),
    )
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
      <el-form-item :label="mt('sourceFolder')" required>
        <div class="path-row">
          <el-input :model-value="path" @update:model-value="changed" @change="inspectPastedPath" />
          <button type="button" class="button" :disabled="inspecting" @click="choose">
            <Icon name="folder_open" :size="15" />{{ mt('chooseFolder') }}
          </button>
        </div>
      </el-form-item>
      <section v-if="inspection" class="source-inspection" :aria-label="mt('sourceInspection')">
        <div class="inspection-facts">
          <span class="status-tag">{{ mtOr(inspection.detected_format) }}</span>
          <span>{{ mt('images') }} {{ inspection.image_count }}</span>
          <span v-if="inspection.matched_pair_count !== null">
            {{ mt('matchedPairs') }} {{ inspection.matched_pair_count }}
          </span>
          <span v-else>{{ mt('annotationFiles') }} {{ inspection.annotation_file_count }}</span>
          <span>{{ mt('groups') }} {{ inspection.suggested_group_count ?? 0 }}</span>
          <span class="status-tag" :class="inspection.compatible ? 'succeeded' : 'failed'">
            {{ mt(inspection.compatible ? 'formatCompatible' : 'formatIncompatible') }}
          </span>
        </div>
        <div v-if="inspection.warnings?.length" class="inspection-warnings">
          <span v-for="warning in inspection.warnings ?? []" :key="warning">{{ warning }}</span>
        </div>
      </section>
      <el-form-item :label="mt('datasetName')" required>
        <el-input v-model="name" maxlength="80" />
      </el-form-item>
      <div class="pair">
        <el-form-item :label="mt('dataFormat')">
          <YSelect v-model="format" :options="formats" :aria-label="mt('dataFormat')" />
        </el-form-item>
        <el-form-item :label="mt('groupBy')">
          <YSelect v-model="groupBy" :options="groups" :aria-label="mt('groupBy')" />
        </el-form-item>
      </div>
      <el-form-item v-if="groupBy === 'pattern'" :label="mt('groupPattern')" required>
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
