<script setup lang="ts" generic="T extends number | undefined">
import {
  NumberFieldDecrement,
  NumberFieldIncrement,
  NumberFieldInput,
  NumberFieldRoot,
} from 'reka-ui'
import Icon from '../app/Icon.vue'

const model = defineModel<T>({ required: true })
withDefaults(
  defineProps<{
    min?: number
    max?: number
    step?: number
    precision?: number
    unit?: string
    ariaLabel?: string
    disabled?: boolean
    width?: string
  }>(),
  {
    min: undefined,
    max: undefined,
    step: 1,
    precision: undefined,
    unit: undefined,
    ariaLabel: undefined,
    width: '168px',
  },
)
const emit = defineEmits<{ change: [value: number] }>()
function update(value: number | undefined) {
  // A cleared field keeps the last valid value instead of writing NaN into the model.
  if (value === undefined || Number.isNaN(value) || value === model.value) return
  model.value = value as T
  emit('change', value)
}
</script>
<template>
  <NumberFieldRoot
    class="y-number"
    :model-value="model"
    :min="min"
    :max="max"
    :step="step"
    :step-snapping="false"
    :disabled="disabled"
    :format-options="{
      useGrouping: false,
      ...(precision === undefined ? {} : { maximumFractionDigits: precision, minimumFractionDigits: precision }),
    }"
    locale="en-US"
    :style="{ width }"
    @update:model-value="update"
  >
    <NumberFieldDecrement class="y-number-step" tabindex="-1"><Icon name="subtract" :size="12" /></NumberFieldDecrement>
    <NumberFieldInput class="y-number-input" :aria-label="ariaLabel" />
    <span v-if="unit" class="y-number-unit">{{ unit }}</span>
    <NumberFieldIncrement class="y-number-step" tabindex="-1"><Icon name="add" :size="12" /></NumberFieldIncrement>
  </NumberFieldRoot>
</template>
