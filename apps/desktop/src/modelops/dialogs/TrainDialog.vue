<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { confirmAction } from '../../app/confirm'
import YSelect from '../../ui/YSelect.vue'
import { useDialogLayer } from '../../ui/layers'
import { useModelops, type CvRecord } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt } from '../zh-CN'
import { dinoBackbones, type DinoSelection } from '../dinov3'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{
  splits: CvRecord[]
  splitId?: string
  dino?: DinoSelection
}>()
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
type Size = 'n' | 's' | 'm' | 'l' | 'x'
type Device = 'auto' | 'cpu' | 'cuda:0'
const split = ref(''),
  size = ref<Size>('n'),
  epochs = ref(100),
  imgsz = ref(640),
  batch = ref(16),
  patience = ref(50),
  seed = ref(0),
  device = ref<Device>('auto'),
  busy = ref(false)
const splitOptions = computed(() =>
  props.splits.map((item) => {
    const counts = (item.data.counts ?? {}) as Record<string, number>
    return {
      value: item.id,
      label: item.name,
      hint: `${counts.train ?? 0} / ${counts.val ?? 0} / ${counts.test ?? 0}`,
    }
  }),
)
const semantic = computed(() => store.detail?.task.task_type === 'semantic_segmentation')
const supportsDino = computed(
  () => semantic.value || store.detail?.task.task_type === 'image_classification',
)
const normalFamily = computed(() => (semantic.value ? 'segformer' : 'yolo'))
const family = ref<'segformer' | 'yolo' | 'dinov3'>('yolo')
const repo = ref(dinoBackbones[0].value)
const families = computed(() => [
  { value: normalFamily.value, label: semantic.value ? 'SegFormer' : 'YOLO26' },
  { value: 'dinov3' as const, label: mt('dinoHead') },
])
const segformerBases = { n: 'B0', s: 'B1', m: 'B2', l: 'B3', x: 'B5' } as const
const sizes = computed(() =>
  (['n', 's', 'm', 'l', 'x'] as const).map((value) => ({
    value,
    label: semantic.value ? `SegFormer-${segformerBases[value]}` : `YOLO26${value}`,
  })),
)
const devices = computed(() => [
  { value: 'auto' as Device, label: mt('deviceAuto') },
  { value: 'cpu' as Device, label: 'CPU' },
  ...(store.runtime?.cuda_available
    ? [{ value: 'cuda:0' as Device, label: store.runtime.devices?.[0]?.name ?? 'CUDA' }]
    : []),
])
watch(open, (value) => {
  if (!value) return
  split.value = props.splitId || props.splits.at(-1)?.id || ''
  family.value = props.dino ? 'dinov3' : normalFamily.value
  if (props.dino) {
    repo.value = props.dino.repo
    imgsz.value = props.dino.imgsz
  }
  // SegFormer trains well at a smaller batch on 12 GB GPUs.
  if (semantic.value && batch.value === 16) batch.value = 8
})
watch(family, (value, before) => {
  if (!open.value) return
  if (value === 'dinov3') {
    imgsz.value = props.dino?.imgsz ?? 224
    batch.value = 8
    epochs.value = 20
  } else if (before === 'dinov3') {
    imgsz.value = 640
    batch.value = semantic.value ? 8 : 16
    epochs.value = 100
  }
})
const valid = computed(() => !!split.value && (family.value !== 'dinov3' || imgsz.value % 16 === 0))
async function submit() {
  if (!valid.value || busy.value) return
  busy.value = true
  try {
    if (family.value === 'dinov3') {
      try {
        await confirmAction(repo.value, mt('getDinoBackbone'))
      } catch {
        return
      }
    }
    const dino = family.value === 'dinov3'
    const job = await workbench.perform(() =>
      store.train({
        split_id: split.value,
        family: family.value,
        ...(dino
          ? {
              base_repo: repo.value,
              base_revision: props.dino?.repo === repo.value ? props.dino?.revision : undefined,
              base_source: props.dino?.repo === repo.value ? props.dino?.source : undefined,
            }
          : {}),
        workers: dino ? 0 : 2,
        model_size: size.value,
        epochs: epochs.value,
        imgsz: imgsz.value,
        batch: batch.value,
        patience: patience.value,
        seed: seed.value,
        device: device.value,
      }),
    )
    if (job) {
      ElMessage.success(mt('trainingSubmitted'))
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
    :title="mt('startTraining')"
    width="520px"
    append-to-body
    class="agent-dialog"
  >
    <el-form label-position="top" @submit.prevent="submit">
      <el-form-item :label="mt('split')" required>
        <YSelect v-model="split" :options="splitOptions" :aria-label="mt('split')" />
      </el-form-item>
      <div class="grid">
        <el-form-item v-if="supportsDino" :label="mt('family')">
          <YSelect v-model="family" :options="families" :aria-label="mt('family')" />
        </el-form-item>
        <el-form-item v-if="family === 'dinov3'" :label="mt('baseModel')">
          <YSelect v-model="repo" :options="dinoBackbones" :aria-label="mt('baseModel')" />
        </el-form-item>
        <el-form-item v-else :label="mt('modelSize')">
          <YSelect v-model="size" :options="sizes" :aria-label="mt('modelSize')" />
        </el-form-item>
        <el-form-item :label="mt('device')">
          <YSelect v-model="device" :options="devices" :aria-label="mt('device')" />
        </el-form-item>
        <el-form-item :label="mt('epochs')">
          <el-input-number v-model="epochs" :min="1" :max="2000" controls-position="right" />
        </el-form-item>
        <el-form-item :label="mt('imgsz')">
          <el-input-number
            v-model="imgsz"
            :min="64"
            :max="2048"
            :step="family === 'dinov3' ? 16 : 32"
            controls-position="right"
          />
        </el-form-item>
        <el-form-item :label="mt('batch')">
          <el-input-number v-model="batch" :min="1" :max="512" controls-position="right" />
        </el-form-item>
        <el-form-item :label="mt('patience')">
          <el-input-number v-model="patience" :min="1" :max="2000" controls-position="right" />
        </el-form-item>
        <el-form-item :label="mt('seed')">
          <el-input-number v-model="seed" :min="0" controls-position="right" />
        </el-form-item>
      </div>
    </el-form>
    <template #footer>
      <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
      <button type="button" class="button primary" :disabled="!valid || busy" @click="submit">
        {{ mt('startTraining') }}
      </button>
    </template>
  </el-dialog>
</template>

<style scoped>
.grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 12px;
}
.grid :deep(.el-input-number) {
  width: 100%;
}
</style>
