<script setup lang="ts">
import { VisuallyHidden } from 'reka-ui'
import { ref } from 'vue'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const props = defineProps<{ message: string }>()
const copyLabel = ref<'copy' | 'copied' | 'copyFailed'>('copy')
const copyIcons = { copy: 'copy', copied: 'checkmark', copyFailed: 'error_circle' }

async function copyMessage() {
  try {
    await navigator.clipboard.writeText(props.message)
    copyLabel.value = 'copied'
  } catch {
    copyLabel.value = 'copyFailed'
  }
}
</script>

<template>
  <div class="error-toast-content">
    <span class="error-toast-text">{{ message }}</span>
    <button
      type="button"
      class="error-toast-copy"
      :aria-label="t(copyLabel)"
      :title="t(copyLabel)"
      @click="copyMessage"
    >
      <Icon :name="copyIcons[copyLabel]" :size="16" />
    </button>
    <VisuallyHidden aria-live="polite">{{ copyLabel === 'copy' ? '' : t(copyLabel) }}</VisuallyHidden>
  </div>
</template>

<style scoped>
.error-toast-content {
  display: flex;
  align-items: center;
  gap: 12px;
}
.error-toast-text {
  min-width: 0;
  max-width: min(56ch, 55vw);
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.error-toast-copy {
  display: grid;
  place-items: center;
  flex: none;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: var(--yz-radius);
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.error-toast-copy:hover {
  background: var(--yz-hover);
}
.error-toast-copy:focus-visible {
  outline: 2px solid var(--yz-accent);
  outline-offset: 2px;
}
</style>
