<script setup lang="ts">
import { ref } from 'vue'
import {
  openClassicEntity,
  openClassicPage,
  type ClassicEntityTarget,
  type ClassicTarget,
} from '../app/classicNavigation'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const props = defineProps<{
  target: ClassicTarget | ClassicEntityTarget
  label?: string
  disabled?: boolean
}>()
const busy = ref(false)
async function open() {
  if (busy.value) return
  busy.value = true
  try {
    const target = props.target
    await useWorkbench().perform(() =>
      'entityType' in target ? openClassicEntity(target) : openClassicPage(target),
    )
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <button type="button" class="classic-link" :disabled="disabled || busy" @click="open">
    <Icon name="board" :size="16" />
    <span class="classic-link-label">{{ label || t('openInClassic') }}</span>
    <Icon name="arrow_right" :size="14" />
  </button>
</template>
<style scoped>
.classic-link {
  display: inline-flex;
  align-items: center;
  align-self: flex-start;
  gap: 8px;
  width: fit-content;
  max-width: 100%;
  min-height: 36px;
  padding: 7px 12px;
  border: 1px solid color-mix(in srgb, var(--yz-accent) 20%, var(--yz-border));
  border-radius: 8px;
  background: color-mix(in srgb, var(--yz-accent-soft) 65%, var(--yz-panel));
  color: var(--yz-accent);
  font: 500 13px/20px var(--yz-font);
  text-align: left;
  text-decoration: none;
  cursor: pointer;
  transition:
    background 120ms ease,
    border-color 120ms ease;
}
.classic-link:hover:not(:disabled) {
  border-color: color-mix(in srgb, var(--yz-accent) 48%, var(--yz-border));
  background: var(--yz-accent-soft);
}
.classic-link:active:not(:disabled) {
  background: color-mix(in srgb, var(--yz-accent) 14%, var(--yz-panel));
}
.classic-link:disabled {
  opacity: 0.5;
  cursor: default;
}
.classic-link-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.classic-link > .icon {
  flex: none;
}
</style>
