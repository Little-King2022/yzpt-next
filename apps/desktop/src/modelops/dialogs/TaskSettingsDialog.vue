<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { useDialogLayer } from '../../ui/layers'
import { mt } from '../zh-CN'

const open = defineModel<boolean>({ required: true })
const store = useModelops(), workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
const name = ref(''), classes = ref(''), description = ref(''), crop = ref(''), view = ref(''), sensor = ref('')
const busy = ref(false)

watch(open, (value) => {
  const task = store.selectedTask
  if (!value || !task) return
  name.value = task.name
  classes.value = task.classes.join('，')
  description.value = task.description
  crop.value = String(task.applicability.crop ?? '')
  view.value = String(task.applicability.view ?? '')
  sensor.value = String(task.applicability.sensor ?? '')
})

async function save() {
  const task = store.selectedTask
  if (!task || !name.value.trim() || busy.value) return
  busy.value = true
  try {
    const done = await workbench.perform(async () => {
      await store.patchTask(task.id, {
        name: name.value.trim(), description: description.value.trim(),
        classes: classes.value.split(/[,，、\n]/).map((item) => item.trim()).filter(Boolean),
        applicability: {
          ...task.applicability,
          crop: crop.value.trim() || null, view: view.value.trim() || null,
          sensor: sensor.value.trim() || null,
        },
      })
      await store.refreshDetail()
      return true
    })
    if (done) {
      ElMessage.success(mt('save'))
      open.value = false
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog v-model="open" :z-index="layer" :close-on-press-escape="canCloseOnEscape"
    :title="mt('editTask')" width="520px" append-to-body class="agent-dialog">
    <el-form label-position="top" @submit.prevent="save">
      <el-form-item :label="mt('taskName')" required><el-input v-model="name" maxlength="80" /></el-form-item>
      <el-form-item :label="mt('classes')"><el-input v-model="classes" maxlength="500" /></el-form-item>
      <el-form-item :label="mt('description')"><el-input v-model="description" type="textarea" :rows="3" maxlength="2000" /></el-form-item>
      <div class="triple">
        <el-form-item :label="mt('crop')"><el-input v-model="crop" maxlength="60" /></el-form-item>
        <el-form-item :label="mt('view')"><el-input v-model="view" maxlength="60" /></el-form-item>
        <el-form-item :label="mt('sensor')"><el-input v-model="sensor" maxlength="60" /></el-form-item>
      </div>
    </el-form>
    <template #footer>
      <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
      <button type="button" class="button primary" :disabled="!name.trim() || busy" @click="save">{{ mt('save') }}</button>
    </template>
  </el-dialog>
</template>

<style scoped>
.triple { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
</style>
