<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { authorizedFetch } from '../../api/client'
import { useWorkbench } from '../../stores/workbench'
import { t } from '../../app/i18n'
import { crsDisplayName } from '../../app/crs'
const props = defineProps<{ multiple?: boolean }>()
const model = defineModel<string[]>({ required: true })
const store = useWorkbench()
const rasters = computed(() => store.datasets.filter((item) => item.data.kind === 'raster'))
const thumbnails = ref<Record<string, string>>({})
let generation = 0
watch(
  rasters,
  async (items, _, cleanup) => {
    const current = ++generation
    const controller = new AbortController()
    cleanup(() => controller.abort())
    for (const item of items) {
      if (controller.signal.aborted) return
      if (thumbnails.value[item.id] || !item.data.thumbnail_rel) continue
      try {
        const response = await authorizedFetch(`/api/v1/datasets/${item.id}/thumbnail`, {
          signal: controller.signal,
        })
        if (!response.ok) continue
        const blob = await response.blob()
        if (generation !== current || controller.signal.aborted) return
        thumbnails.value[item.id] = URL.createObjectURL(blob)
      } catch {
        // Preview availability must not prevent selection or outlive the picker.
        return
      }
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
        class="dataset-label"
        ><span class="dataset-name">{{ item.name }}</span
        ><small class="muted">{{ crsDisplayName(item.data.crs) }}</small></span
      ><span v-if="model.includes(item.id)" class="chip">{{ model.indexOf(item.id) + 1 }}</span>
    </button>
  </div>
</template>
<style scoped>
.dataset-picker {
  min-width: 0;
  display: grid;
  gap: 4px;
  max-height: 140px;
  overflow: auto;
}
.dataset-option {
  min-width: 0;
  width: 100%;
  box-sizing: border-box;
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
  background: color-mix(in srgb, var(--yz-accent) 9%, var(--yz-panel));
}
img {
  flex-shrink: 0;
  width: 48px;
  height: 36px;
  object-fit: cover;
}
small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dataset-label {
  min-width: 0;
  flex: 1;
}
.dataset-name {
  display: block;
  overflow-wrap: anywhere;
}
.chip {
  flex-shrink: 0;
}
</style>
