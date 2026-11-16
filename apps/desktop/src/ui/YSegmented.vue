<script setup lang="ts">
import { ToggleGroupItem, ToggleGroupRoot } from 'reka-ui'
import Icon from '../app/Icon.vue'

export interface SegmentOption {
  value: string
  label: string
  icon?: string
}
const model = defineModel<string>({ required: true })
defineProps<{ options: SegmentOption[]; ariaLabel?: string; disabled?: boolean; size?: 'sm' }>()
const emit = defineEmits<{ change: [value: string] }>()
function update(value: unknown) {
  // A segmented control always keeps one value; clicking the active segment is a no-op.
  if (typeof value !== 'string' || !value || value === model.value) return
  model.value = value
  emit('change', value)
}
</script>
<template>
  <ToggleGroupRoot
    type="single"
    class="y-segmented"
    :class="size"
    :model-value="model"
    :disabled="disabled"
    :aria-label="ariaLabel"
    @update:model-value="update"
  >
    <ToggleGroupItem
      v-for="option in options"
      :key="option.value"
      :value="option.value"
      class="y-segment"
      :aria-label="option.label"
    >
      <Icon v-if="option.icon" :name="option.icon" :size="14" />{{ option.label }}
    </ToggleGroupItem>
  </ToggleGroupRoot>
</template>
