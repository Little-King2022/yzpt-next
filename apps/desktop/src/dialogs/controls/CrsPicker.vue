<script setup lang="ts">
import YCombobox from '../../ui/YCombobox.vue'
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
const options = computed(() => {
  const list = items.value.map((item) => ({
    value: item.code,
    label: `${item.code} · ${item.name}`,
    badge: item.recommended ? t('recommended') : undefined,
  }))
  // Keep the current code labelled even when the latest search did not return it.
  if (model.value && !list.some((item) => item.value === model.value))
    list.unshift({ value: model.value, label: model.value, badge: undefined })
  return list
})
</script>
<template>
  <YCombobox
    v-model="model"
    remote
    :options="options"
    :aria-label="t('crs')"
    width="100%"
    @search="(q) => store.perform(() => search(q))"
  />
</template>
