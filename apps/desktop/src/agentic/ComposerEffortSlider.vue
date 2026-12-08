<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { t } from '../app/i18n'
import type { ReasoningEffort } from '../stores/agent'

const props = defineProps<{
  modelValue: ReasoningEffort
  options: { value: ReasoningEffort; label: string }[]
}>()
const emit = defineEmits<{ 'update:modelValue': [value: ReasoningEffort] }>()

const lastStep = computed(() => Math.max(0, props.options.length - 1))
const activeStep = computed(() => Math.max(0, props.options.findIndex(({ value }) => value === props.modelValue)))
const dragStep = ref<number>()
const shownStep = computed(() => dragStep.value ?? activeStep.value)
const ratio = (step: number) => step / Math.max(lastStep.value, 1)
const progress = (step: number) => `${ratio(step) * 100}%`

function choose(step: number) {
  const option = props.options[Math.min(lastStep.value, Math.max(0, step))]
  if (option && option.value !== props.modelValue) emit('update:modelValue', option.value)
}

function update(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const position = input.valueAsNumber
  const step = Math.round(position)
  if (dragStep.value !== undefined) dragStep.value = position
  else input.valueAsNumber = step
  choose(step)
}

function startDrag(event: PointerEvent) {
  if (!event.isPrimary || event.button !== 0) return
  dragStep.value = activeStep.value
  window.addEventListener('pointerup', stopDrag)
  window.addEventListener('pointercancel', stopDrag)
}

function stopDrag() {
  dragStep.value = undefined
  window.removeEventListener('pointerup', stopDrag)
  window.removeEventListener('pointercancel', stopDrag)
}

function adjust(event: KeyboardEvent) {
  let step = activeStep.value
  switch (event.key) {
    case 'ArrowLeft':
    case 'ArrowDown':
    case 'PageDown':
      step--
      break
    case 'ArrowRight':
    case 'ArrowUp':
    case 'PageUp':
      step++
      break
    case 'Home':
      step = 0
      break
    case 'End':
      step = lastStep.value
      break
    default:
      return
  }
  event.preventDefault()
  choose(step)
}

onBeforeUnmount(stopDrag)
</script>

<template>
  <div
    class="composer-effort-slider"
    :class="{ dragging: dragStep !== undefined }"
    :style="{ '--effort-progress': progress(shownStep), '--effort-ratio': ratio(shownStep) }"
  >
    <div class="composer-effort-rail" aria-hidden="true">
      <div class="composer-effort-fill" />
      <div class="composer-effort-marks">
        <span
          v-for="(option, step) in options"
          :key="option.value"
          class="composer-effort-mark"
          :class="{ passed: step < activeStep }"
          :style="{ left: progress(step) }"
        />
      </div>
    </div>
    <div class="composer-effort-thumb-travel" aria-hidden="true">
      <span class="composer-effort-thumb" />
    </div>
    <input
      class="composer-effort-input"
      type="range"
      min="0"
      :max="lastStep"
      step="any"
      :value="shownStep"
      :disabled="lastStep === 0"
      :aria-label="t('reasoningEffort')"
      :aria-valuetext="options[activeStep]?.label"
      @pointerdown="startDrag"
      @input="update"
      @change="stopDrag"
      @blur="stopDrag"
      @keydown="adjust"
    />
  </div>
</template>

<style scoped>
.composer-effort-slider {
  --effort-thumb-size: 24px;
  --effort-thumb-inset: calc(var(--effort-thumb-size) / 2);
  --effort-transition: 230ms cubic-bezier(0.2, 0.8, 0.28, 1);
  --effort-bright: color-mix(in srgb, var(--yz-accent) 61%, #64ddbd);
  position: relative;
  isolation: isolate;
  block-size: 32px;
}

.composer-effort-rail {
  position: absolute;
  inset: 7px 0;
  overflow: hidden;
  border-radius: 8px;
  background: color-mix(in srgb, var(--yz-accent) 9%, var(--yz-subtle));
  box-shadow: inset 0 1px 3px color-mix(in srgb, var(--yz-text) 12%, transparent);
}

.composer-effort-fill {
  position: absolute;
  inset: 0 auto 0 0;
  inline-size: calc(var(--effort-thumb-inset) + (100% - var(--effort-thumb-size)) * var(--effort-ratio));
  overflow: hidden;
  background: linear-gradient(100deg, var(--yz-accent) 15%, var(--effort-bright));
  transition: inline-size var(--effort-transition);
}

.composer-effort-fill::after {
  position: absolute;
  inset: 0;
  background: linear-gradient(112deg, transparent 36%, #ffffff4a 50%, transparent 64%);
  background-position: 120% 50%;
  background-size: 220% 100%;
  content: '';
  animation: composer-effort-glint 2.9s ease-in-out infinite;
}

@keyframes composer-effort-glint {
  70%, 100% { background-position: -120% 50%; }
}

.composer-effort-marks,
.composer-effort-thumb-travel {
  position: absolute;
  inset: 0 var(--effort-thumb-inset);
}

.composer-effort-mark {
  position: absolute;
  top: 50%;
  inline-size: 4px;
  block-size: 4px;
  border-radius: 50%;
  background: color-mix(in srgb, var(--yz-muted) 60%, transparent);
  transform: translate(-50%, -50%);
  transition: background-color 150ms var(--yz-ease);
}

.composer-effort-mark.passed { background: #ffffffb0; }

.composer-effort-thumb {
  position: absolute;
  top: 50%;
  left: var(--effort-progress);
  display: grid;
  place-items: center;
  inline-size: var(--effort-thumb-size);
  block-size: var(--effort-thumb-size);
  border: 1px solid color-mix(in srgb, var(--yz-accent) 28%, var(--yz-panel));
  border-radius: 50%;
  background: color-mix(in srgb, white 88%, var(--yz-panel));
  box-shadow: 0 1px 5px color-mix(in srgb, var(--yz-text) 20%, transparent);
  transform: translate(-50%, -50%);
  transition: left var(--effort-transition), scale 150ms var(--yz-ease);
}

.composer-effort-thumb::after {
  inline-size: 6px;
  block-size: 6px;
  border-radius: 2px;
  background: var(--yz-accent);
  content: '';
}

.composer-effort-input {
  position: absolute;
  inset: 0;
  box-sizing: border-box;
  inline-size: 100%;
  block-size: 100%;
  margin: 0;
  padding: 0;
  border: 0;
  outline: none;
  background: transparent;
  appearance: none;
  opacity: 0;
  cursor: grab;
}

.composer-effort-input::-webkit-slider-runnable-track { block-size: var(--effort-thumb-size); }
.composer-effort-input::-webkit-slider-thumb {
  inline-size: var(--effort-thumb-size);
  block-size: var(--effort-thumb-size);
  appearance: none;
}

.composer-effort-input:active { cursor: grabbing; }
.composer-effort-input:disabled { cursor: default; }
.composer-effort-slider.dragging .composer-effort-thumb {
  scale: 1.07;
  transition-duration: 55ms, 120ms;
}
.composer-effort-slider.dragging .composer-effort-fill { transition-duration: 55ms; }
.composer-effort-slider:has(.composer-effort-input:focus-visible) .composer-effort-thumb {
  outline: 2px solid var(--yz-accent);
  outline-offset: 2px;
}

:root[data-motion='reduced'] .composer-effort-thumb,
:root[data-motion='reduced'] .composer-effort-mark,
:root[data-motion='reduced'] .composer-effort-fill,
:root[data-motion='reduced'] .composer-effort-fill::after {
  scale: none;
  transition: none;
  animation: none;
}

@media (prefers-reduced-motion: reduce) {
  .composer-effort-slider :is(.composer-effort-thumb, .composer-effort-mark, .composer-effort-fill),
  .composer-effort-fill::after {
    scale: none;
    transition: none;
    animation: none;
  }
}
</style>
