<script setup lang="ts">
import { ref } from 'vue'
import { t } from '../app/i18n'
const props = defineProps<{ title: string; stub?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const position = ref({ x: Math.max(0, window.innerWidth - 530), y: 190 })
function drag(event: PointerEvent) {
  if ((event.target as HTMLElement).closest('button')) return
  const element = event.currentTarget as HTMLElement
  element.setPointerCapture(event.pointerId)
  const start = { x: event.clientX - position.value.x, y: event.clientY - position.value.y }
  element.onpointermove = (e) => {
    position.value = {
      x: Math.max(0, Math.min(window.innerWidth - 200, e.clientX - start.x)),
      y: Math.max(0, Math.min(window.innerHeight - 80, e.clientY - start.y)),
    }
  }
  element.onpointerup = () => {
    element.onpointermove = null
    element.onpointerup = null
  }
}
</script>
<template>
  <section
    class="tool-window"
    role="dialog"
    :aria-label="props.title"
    :style="{ left: `${position.x}px`, top: `${position.y}px` }"
  >
    <header @pointerdown="drag">
      <strong>{{ title }}</strong
      ><span v-if="stub" class="chip">{{ t('wip') }}</span
      ><span class="spacer" /><button class="button small" @click="emit('close')">
        {{ t('cancel') }}
      </button>
    </header>
    <div class="tool-body"><slot /></div>
    <footer class="button-row end"><slot name="footer" /></footer>
  </section>
</template>
<style scoped>
.tool-window {
  position: fixed;
  z-index: 100;
  width: min(500px, 95vw);
  background: var(--yz-panel);
  color: var(--yz-text);
  border: 1px solid var(--yz-border);
  box-shadow: 0 6px 24px #0003;
  border-radius: var(--yz-radius-sm);
}
header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  cursor: move;
  touch-action: none;
  border-bottom: 1px solid var(--yz-border);
}
.tool-body {
  padding: 12px;
  max-height: min(58vh, 600px);
  overflow: auto;
  display: grid;
  gap: 10px;
}
footer {
  padding: 10px 12px;
  border-top: 1px solid var(--yz-border);
}
:deep(.button-row) {
  margin-top: 0;
  flex-wrap: wrap;
}
</style>
