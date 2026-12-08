<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
const props = defineProps<{ title: string; stub?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const position = ref({ x: Math.max(0, window.innerWidth - 530), y: 190 })
const frame = ref<HTMLElement>()
let observer: ResizeObserver | undefined
function constrain() {
  if (!frame.value) return
  const { width, height } = frame.value.getBoundingClientRect()
  position.value = {
    x: Math.max(12, Math.min(window.innerWidth - width - 12, position.value.x)),
    y: Math.max(12, Math.min(window.innerHeight - height - 12, position.value.y)),
  }
}
onMounted(async () => {
  await nextTick()
  constrain()
  observer = new ResizeObserver(constrain)
  if (frame.value) observer.observe(frame.value)
  window.addEventListener('resize', constrain)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  window.removeEventListener('resize', constrain)
})
function drag(event: PointerEvent) {
  if ((event.target as HTMLElement).closest('button')) return
  const element = event.currentTarget as HTMLElement
  element.setPointerCapture(event.pointerId)
  const start = { x: event.clientX - position.value.x, y: event.clientY - position.value.y }
  element.onpointermove = (e) => {
    position.value = {
      x: e.clientX - start.x,
      y: e.clientY - start.y,
    }
    constrain()
  }
  element.onpointerup = () => {
    element.onpointermove = null
    element.onpointerup = null
    element.onpointercancel = null
  }
  element.onpointercancel = element.onpointerup
}
</script>
<template>
  <section
    ref="frame"
    class="tool-window"
    role="dialog"
    :aria-label="props.title"
    :style="{ left: `${position.x}px`, top: `${position.y}px` }"
  >
    <header @pointerdown="drag">
      <strong>{{ title }}</strong
      ><span v-if="stub" class="chip">{{ t('wip') }}</span
      ><span class="spacer" /><button
        class="agent-icon-button"
        :aria-label="t('close')"
        :title="t('close')"
        @click="emit('close')"
      >
        <Icon name="dismiss" :size="16" />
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
  width: min(500px, calc(100vw - 24px));
  max-height: calc(100vh - 24px);
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--yz-panel);
  color: var(--yz-text);
  border: 1px solid var(--yz-border);
  box-shadow: 0 6px 24px #0003;
  border-radius: var(--yz-radius-sm);
}
header {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  cursor: move;
  touch-action: none;
  border-bottom: 1px solid var(--yz-border);
}
.tool-body {
  min-height: 0;
  padding: 12px;
  max-height: min(58vh, 600px);
  overflow: auto;
  display: grid;
  gap: 10px;
}
footer {
  flex-shrink: 0;
  padding: 10px 12px;
  border-top: 1px solid var(--yz-border);
}
:deep(.button-row) {
  margin-top: 0;
  flex-wrap: wrap;
}
</style>
