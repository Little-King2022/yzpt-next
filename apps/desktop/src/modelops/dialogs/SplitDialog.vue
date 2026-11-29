<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import YSelect from '../../ui/YSelect.vue'
import { useDialogLayer } from '../../ui/layers'
import { useModelops, type CvRecord } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt, mtOr } from '../zh-CN'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{
  dataset?: CvRecord | null
  snapshot?: CvRecord | null
  agentic?: boolean
}>()
const emit = defineEmits<{ created: [record: CvRecord] }>()
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)

type Strategy = 'grouped' | 'source'
const strategy = ref<Strategy>('grouped')
const groupKey = ref('group')
const ratioTrain = ref(0.7)
const ratioVal = ref(0.15)
const ratioTest = ref(0.15)
const seed = ref(0)
const busy = ref(false)

const targetDataset = computed(() => {
  if (props.dataset) return props.dataset
  if (props.snapshot) {
    const id = String(props.snapshot.data.dataset_id ?? '')
    return store.detail?.datasets.find((item) => item.id === id) ?? null
  }
  return null
})
const targetSnapshot = computed(() => {
  if (props.snapshot) return props.snapshot
  if (!props.dataset) return null
  return (
    [...(store.detail?.snapshots ?? [])]
      .reverse()
      .find((item) => item.data.dataset_id === props.dataset?.id) ?? null
  )
})
const sourceSplits = computed(() =>
  ((targetDataset.value?.data.source_splits ?? []) as string[]).filter(Boolean),
)
const supportsSourceSplit = computed(
  () => sourceSplits.value.includes('train') && sourceSplits.value.length >= 2,
)
const imageCount = computed(() =>
  Number(targetSnapshot.value?.data.image_count ?? targetDataset.value?.data.image_count ?? 0),
)
const groupCount = computed(() =>
  Number(targetSnapshot.value?.data.group_count ?? targetDataset.value?.data.group_count ?? 0),
)
const groupKeys = computed(() => {
  const extra = Array.isArray(targetSnapshot.value?.data.group_keys)
    ? (targetSnapshot.value?.data.group_keys as string[])
    : []
  return ['group', ...extra].map((value) => ({
    value: String(value),
    label: mtOr('group_' + String(value)),
  }))
})
const strategies = computed(() => [
  { value: 'grouped' as Strategy, label: mt('reSplitByGroup') },
  ...(supportsSourceSplit.value
    ? [{ value: 'source' as Strategy, label: mt('useSourceSplit') }]
    : []),
])
const blocker = computed(() => {
  if (groupKey.value !== 'group') return ''
  if (strategy.value === 'grouped' && groupCount.value < 3) return mt('groupInsufficient')
  if (strategy.value === 'source' && groupCount.value < 2) return mt('groupCrossSplit')
  return ''
})
const ratiosValid = computed(
  () =>
    ratioTrain.value > 0 &&
    ratioVal.value > 0 &&
    ratioTest.value > 0 &&
    ratioTrain.value + ratioVal.value + ratioTest.value > 0,
)
const valid = computed(
  () =>
    !!(targetSnapshot.value || targetDataset.value) &&
    !blocker.value &&
    (strategy.value === 'source' || ratiosValid.value),
)

watch(open, (value) => {
  if (!value) return
  groupKey.value = 'group'
  ratioTrain.value = 0.7
  ratioVal.value = 0.15
  ratioTest.value = 0.15
  seed.value = 0
  strategy.value =
    supportsSourceSplit.value && groupCount.value < 3 && groupCount.value >= 2
      ? 'source'
      : 'grouped'
})

async function submit() {
  if (!valid.value || busy.value) return
  busy.value = true
  try {
    const record = await workbench.perform(async () => {
      let snapshotId = targetSnapshot.value?.id
      if (!snapshotId && targetDataset.value) {
        const snap = await store.createSnapshot(targetDataset.value.id)
        snapshotId = snap.id
      }
      if (!snapshotId) return null
      return store.createSplit({
        snapshot_id: snapshotId,
        strategy: strategy.value,
        ratios: [ratioTrain.value, ratioVal.value, ratioTest.value],
        seed: seed.value,
        group_key: groupKey.value,
      })
    })
    if (record) {
      ElMessage.success(mt('splitCreated'))
      open.value = false
      emit('created', record)
    }
  } finally {
    busy.value = false
  }
}

function handoffToAgent() {
  const name = targetDataset.value?.name || targetSnapshot.value?.name || ''
  open.value = false
  store.askAgent(
    `数据集「${name}」当前仅识别到 ${groupCount.value} 个分组，请分析原因并协助按文件名或单图重新分组后完成划分。`,
    true,
  )
}
</script>

<template>
  <el-dialog
    v-model="open"
    :z-index="layer"
    :close-on-press-escape="canCloseOnEscape"
    :title="targetSnapshot ? mt('createSplit') : mt('prepareSplit')"
    width="460px"
    append-to-body
    class="agent-dialog"
  >
    <div class="split-facts">
      <span class="status-tag">{{ targetDataset?.name ?? targetSnapshot?.name }}</span>
      <span>{{ imageCount }} {{ mt('images') }}</span>
      <span>{{ groupCount }} {{ mt('groups') }}</span>
      <span v-if="sourceSplits.length">{{ sourceSplits.join(' / ') }}</span>
      <span class="status-tag">{{
        targetSnapshot ? mt('stepFrozen') : mt('stepUnfrozen')
      }}</span>
    </div>

    <div v-if="blocker" class="split-blocker" role="alert">
      <Icon name="warning" :size="15" />
      <span>{{ blocker }}（{{ groupCount }}）</span>
      <button
        v-if="props.agentic"
        type="button"
        class="button small"
        @click="handoffToAgent"
      >
        {{ mt('askCvAgent') }}
      </button>
    </div>

    <el-form label-position="top" @submit.prevent="submit">
      <div class="pair">
        <el-form-item :label="mt('splitStrategy')">
          <YSelect v-model="strategy" :options="strategies" :aria-label="mt('splitStrategy')" />
        </el-form-item>
        <el-form-item :label="mt('groupBy')">
          <YSelect v-model="groupKey" :options="groupKeys" :aria-label="mt('groupBy')" />
        </el-form-item>
      </div>
      <div v-if="strategy === 'grouped'" class="triple">
        <el-form-item :label="mt('ratioTrain')">
          <el-input-number v-model="ratioTrain" :min="0.1" :max="0.98" :step="0.05" :precision="2" controls-position="right" />
        </el-form-item>
        <el-form-item :label="mt('ratioVal')">
          <el-input-number v-model="ratioVal" :min="0.01" :max="0.9" :step="0.05" :precision="2" controls-position="right" />
        </el-form-item>
        <el-form-item :label="mt('ratioTest')">
          <el-input-number v-model="ratioTest" :min="0.01" :max="0.9" :step="0.05" :precision="2" controls-position="right" />
        </el-form-item>
      </div>
      <el-form-item v-if="strategy === 'grouped'" :label="mt('seed')">
        <el-input-number v-model="seed" :min="0" controls-position="right" />
      </el-form-item>
    </el-form>
    <template #footer>
      <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
      <button type="button" class="button primary" :disabled="!valid || busy" @click="submit">
        {{ mt('confirmSplit') }}
      </button>
    </template>
  </el-dialog>
</template>

<style scoped>
.split-facts {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  margin-bottom: 12px;
  padding: 8px 10px;
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.split-blocker {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  padding: 8px 10px;
  border-radius: var(--yz-radius);
  background: var(--yz-warning-soft);
  color: var(--yz-warning);
  font-size: var(--yz-fs-sm);
}
.split-blocker .button {
  margin-left: auto;
}
.pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.triple {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}
.triple :deep(.el-input-number) {
  width: 100%;
}
</style>
