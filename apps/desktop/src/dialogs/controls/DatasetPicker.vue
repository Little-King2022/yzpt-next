<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { authorizedFetch } from '../../api/client'
import { useWorkbench } from '../../stores/workbench'
import { t } from '../../app/i18n'
const props = defineProps<{ multiple?: boolean }>()
const model = defineModel<string[]>({ required: true })
const store = useWorkbench()
const rasters = computed(() => store.datasets.filter((item) => item.data.kind === 'raster'))
const thumbnails = ref<Record<string, string>>({})
let generation = 0
watch(
  rasters,
  async (items) => {
    const current = ++generation
    for (const item of items) {
      if (thumbnails.value[item.id] || !item.data.thumbnail_rel) continue
      const response = await authorizedFetch(`/api/v1/datasets/${item.id}/thumbnail`)
      if (!response.ok) continue
      const blob = await response.blob()
      if (generation !== current) return
      thumbnails.value[item.id] = URL.createObjectURL(blob)
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  generation++
  Object.values(thumbnails.value).forEach(URL.revokeObjectURL)
})
function select(id: string) {
  model.value = props.multiple
    ? model.value.includes(id)
      ? model.value.filter((value) => value !== id)
      : [...model.value, id]
    : [id]
}
</script>
<template>
  <div class="dataset-picker" :aria-label="t('input')">
    <button
      v-for="item in rasters"
      :key="item.id"
      type="button"
      class="dataset-option"
      :class="{ active: model.includes(item.id) }"
      :aria-pressed="model.includes(item.id)"
      @click="select(item.id)"
    >
      <img v-if="thumbnails[item.id]" :src="thumbnails[item.id]" alt="" /><span
        >{{ item.name }}<small class="mono muted">{{ item.data.crs }}</small></span
      ><span v-if="model.includes(item.id)" class="chip">{{ model.indexOf(item.id) + 1 }}</span>
    </button>
  </div>
</template>
<style scoped>
.dataset-picker {
  display: grid;
  gap: 4px;
  max-height: 140px;
  overflow: auto;
}
.dataset-option {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 4px;
  text-align: left;
  background: transparent;
  color: inherit;
  border: 1px solid var(--yz-border);
  cursor: pointer;
}
.dataset-option.active {
  border-color: var(--yz-accent);
}
img {
  width: 48px;
  height: 36px;
  object-fit: cover;
}
small {
  display: block;
}
</style>
