<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, unwrap } from '../../api/client'
import type { components } from '../../api/schema'
import { useWorkbench } from '../../stores/workbench'
import { t } from '../../app/i18n'
const model = defineModel<string>({ required: true })
const props = defineProps<{ datasetId?: string }>()
const store = useWorkbench()
const items = ref<components['schemas']['CrsOption'][]>([])
const near = computed(() => {
  const bbox = (
    props.datasetId
      ? store.datasets.find((item) => item.id === props.datasetId)
      : store.activeDataset
  )?.data.bbox
  return bbox?.length === 4 ? `${(bbox[0] + bbox[2]) / 2},${(bbox[1] + bbox[3]) / 2}` : undefined
})
let generation = 0
async function search(q = '') {
  const current = ++generation
  const result = unwrap(
    await api().GET('/api/v1/crs', { params: { query: { q, near: near.value } } }),
  )
  if (current === generation) items.value = result
}
watch(near, () => store.perform(() => search()), { immediate: true })
</script>
<template>
  <el-select
    v-model="model"
    filterable
    remote
    :remote-method="(q: string) => store.perform(() => search(q))"
    :aria-label="t('crs')"
    ><el-option
      v-for="item in items"
      :key="item.code"
      :value="item.code"
      :label="`${item.code} · ${item.name}`"
      ><span>{{ item.code }} · {{ item.name }}</span
      ><span v-if="item.recommended" class="chip">{{ t('recommended') }}</span></el-option
    ></el-select
  >
</template>
