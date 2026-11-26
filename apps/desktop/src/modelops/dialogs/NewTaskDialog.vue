<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import YSelect from '../../ui/YSelect.vue'
import { useDialogLayer } from '../../ui/layers'
import { useModelops, type CvTask } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt } from '../zh-CN'

const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ created: [task: CvTask] }>()
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
type TaskType =
  'object_detection' | 'instance_segmentation' | 'semantic_segmentation' | 'image_classification'
const name = ref(''),
  taskType = ref<TaskType>('object_detection'),
  classes = ref(''),
  crop = ref(''),
  view = ref(''),
  busy = ref(false)
const types = (
  [
    'object_detection',
    'instance_segmentation',
    'semantic_segmentation',
    'image_classification',
  ] as const
).map((value) => ({ value, label: mt(value) }))
watch(open, (value) => {
  if (value) name.value = classes.value = crop.value = view.value = ''
})
async function submit() {
  if (!name.value.trim() || busy.value) return
  busy.value = true
  try {
    const task = await workbench.perform(() =>
      store.createTask({
        name: name.value.trim(),
        task_type: taskType.value,
        description: '',
        classes: classes.value
          .split(/[,，、\n]/)
          .map((item) => item.trim())
          .filter(Boolean),
        applicability: { crop: crop.value.trim() || null, view: view.value.trim() || null },
      }),
    )
    if (task) {
      ElMessage.success(mt('taskCreated'))
      open.value = false
      emit('created', task)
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
    :title="mt('newTask')"
    width="460px"
    append-to-body
    class="agent-dialog"
  >
    <el-form label-position="top" @submit.prevent="submit">
      <el-form-item :label="mt('taskName')" required>
        <el-input v-model="name" maxlength="80" autofocus />
      </el-form-item>
      <el-form-item :label="mt('taskType')">
        <YSelect v-model="taskType" :options="types" :aria-label="mt('taskType')" />
      </el-form-item>
      <el-form-item :label="mt('classes')">
        <el-input v-model="classes" :placeholder="mt('classesPlaceholder')" />
      </el-form-item>
      <div class="pair">
        <el-form-item :label="mt('crop')"><el-input v-model="crop" maxlength="60" /></el-form-item>
        <el-form-item :label="mt('view')"><el-input v-model="view" maxlength="60" /></el-form-item>
      </div>
    </el-form>
    <template #footer>
      <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
      <button type="button" class="button primary" :disabled="!name.trim() || busy" @click="submit">
        {{ mt('create') }}
      </button>
    </template>
  </el-dialog>
</template>

<style scoped>
.pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
</style>
