<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { useWorkbench } from '../stores/workbench'
const props = defineProps<{ side: 'left' | 'right' }>()
const store = useWorkbench()
function start(event: PointerEvent) {
  const key = props.side === 'left' ? 'explorerWidth' : 'inspectorWidth'
  const origin = event.clientX,
    initial = store.panels[key]
  const target = event.currentTarget as HTMLElement
  target.setPointerCapture(event.pointerId)
  const move = (next: PointerEvent) => {
    const delta = (next.clientX - origin) * (props.side === 'left' ? 1 : -1)
    store.panels[key] = Math.round(Math.min(520, Math.max(220, initial + delta)))
  }
  const end = () => {
    target.removeEventListener('pointermove', move)
    target.removeEventListener('pointerup', end)
    store.persistPanels()
  }
  target.addEventListener('pointermove', move)
  target.addEventListener('pointerup', end)
}
</script>
<template>
  <div class="splitter" role="separator" aria-orientation="vertical" @pointerdown="start" />
</template>
