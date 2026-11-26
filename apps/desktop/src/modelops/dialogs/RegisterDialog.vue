<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDialogLayer } from '../../ui/layers'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt } from '../zh-CN'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ candidateId: string; defaultName: string }>()
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
const name = ref(''),
  confidence = ref(0.25),
  iou = ref(0.5),
  busy = ref(false)
watch(open, (value) => {
  if (value) name.value = props.defaultName
})
async function submit() {
  if (!name.value.trim() || busy.value) return
  busy.value = true
  try {
    const model = await workbench.perform(() =>
      store.register({
        candidate_id: props.candidateId,
        name: name.value.trim(),
        confidence: confidence.value,
        iou: iou.value,
      }),
    )
    if (model) {
      ElMessage.success(`${mt('modelRegistered')}：${model.name}`)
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
    :title="mt('registerModel')"
    width="440px"
    append-to-body
    class="agent-dialog"
  >
    <el-form label-position="top" @submit.prevent="submit">
      <el-form-item :label="mt('modelName')" required>
        <el-input v-model="name" maxlength="120" />
      </el-form-item>
      <div class="pair">
        <el-form-item label="Conf">
          <el-input-number v-model="confidence" :min="0.01" :max="1" :step="0.05" :precision="2" controls-position="right" />
        </el-form-item>
        <el-form-item label="IoU">
          <el-input-number v-model="iou" :min="0.05" :max="1" :step="0.05" :precision="2" controls-position="right" />
        </el-form-item>
      </div>
    </el-form>
    <template #footer>
      <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
      <button type="button" class="button primary" :disabled="!name.trim() || busy" @click="submit">
        {{ mt('register') }}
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
.pair :deep(.el-input-number) {
  width: 100%;
}
</style>
