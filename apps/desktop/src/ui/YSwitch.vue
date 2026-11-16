<script setup lang="ts">
import { SwitchRoot, SwitchThumb } from 'reka-ui'
const model = defineModel<boolean>({ required: true })
defineProps<{ ariaLabel?: string; disabled?: boolean; label?: string }>()
const emit = defineEmits<{ change: [value: boolean] }>()
function update(value: boolean) {
  model.value = value
  emit('change', value)
}
</script>
<template>
  <label v-if="label" class="y-switch-field" :class="{ disabled }">
    <SwitchRoot class="y-switch" :model-value="model" :disabled="disabled" @update:model-value="update">
      <SwitchThumb class="y-switch-thumb" />
    </SwitchRoot>
    <span>{{ label }}</span>
  </label>
  <SwitchRoot
    v-else
    class="y-switch"
    :model-value="model"
    :disabled="disabled"
    :aria-label="ariaLabel"
    @update:model-value="update"
  >
    <SwitchThumb class="y-switch-thumb" />
  </SwitchRoot>
</template>
