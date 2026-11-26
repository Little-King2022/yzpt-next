<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDialogLayer } from '../../ui/layers'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt } from '../zh-CN'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ candidateId: string; defaultName: string; semantic: boolean }>()
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
const name = ref(''),
  confidence = ref(0.25),
  iou = ref(0.5),
  gsd = ref<number | null>(null),
  busy = ref(false)
watch(open, (value) => {
  if (value) {
    name.value = props.defaultName
    gsd.value = null
  }
}, { immediate: true })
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
        training_gsd_cm: props.semantic ? gsd.value : undefined,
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
      <el-form-item v-if="semantic" :label="mt('trainingGsd')">
        <el-input-number v-model="gsd" :min="0.0001" :precision="4" :step="0.1" controls-position="right" />
      </el-form-item>
      <div v-else class="pair">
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
