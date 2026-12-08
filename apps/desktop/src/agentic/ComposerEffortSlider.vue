<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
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

const particles = ref<HTMLElement>()
const particleRates: Record<ReasoningEffort, number> = {
  default: 0.8, off: 0, low: 0.5, medium: 1.25, high: 2.5,
}
watch([particles, () => props.modelValue], ([layer, effort]) => {
  // Preserve the position of the dots as a drag crosses into the next level.
  layer?.getAnimations()[0]?.updatePlaybackRate(particleRates[effort])
}, { flush: 'post' })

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
      <div class="composer-effort-fill">
        <span ref="particles" class="composer-effort-particles" :style="{ '--trail-length': `${particleRates[modelValue] * 6}px` }" />
      </div>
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
  --effort-thumb-size: 28px;
  --effort-thumb-inset: calc(var(--effort-thumb-size) / 2);
  --effort-transition: 230ms cubic-bezier(0.2, 0.8, 0.28, 1);
  position: relative;
  isolation: isolate;
  block-size: 34px;
}

.composer-effort-rail {
  position: absolute;
  inset: 4px 0;
  overflow: hidden;
  border-radius: 999px;
  background: light-dark(#e9e9ef, #3c3d49);
  box-shadow: inset 0 0 0 1px light-dark(#2429470a, #ffffff0a);
}

.composer-effort-fill {
  position: absolute;
  inset: 0 auto 0 0;
  inline-size: calc(var(--effort-thumb-inset) + (100% - var(--effort-thumb-size)) * var(--effort-ratio));
  overflow: hidden;
  background: linear-gradient(100deg, #387cf4, #536ef4 55%, #8163ec);
  transition: inline-size var(--effort-transition);
}

.composer-effort-particles {
  --particle-period: 74px;
  position: absolute;
  inset: 0 0 0 calc(-1 * var(--particle-period));
  background-image:
    radial-gradient(circle at 12px 6px, #ffffffbf 0 .8px, transparent 1.4px),
    radial-gradient(circle at 32px 19px, #ffffffa6 0 1px, transparent 1.6px),
    radial-gradient(circle at 55px 11px, #ffffff9c 0 .6px, transparent 1.2px);
  background-size: var(--particle-period) 100%;
  animation: composer-effort-drift 4s linear infinite;
}

.composer-effort-particles::before {
  --streak: linear-gradient(90deg, transparent, #ffffff73 var(--trail-length), transparent var(--trail-length));
  content: '';
  position: absolute;
  inset: 0;
  background-image: var(--streak), var(--streak), var(--streak);
  background-size: var(--particle-period) 1px;
  background-repeat: repeat-x;
  background-position:
    calc(12px - var(--trail-length)) 5.5px,
    calc(32px - var(--trail-length)) 18.5px,
    calc(55px - var(--trail-length)) 10.5px;
}

@keyframes composer-effort-drift {
  to { transform: translateX(var(--particle-period)); }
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
  background: light-dark(#b9bbc8, #747687);
  transform: translate(-50%, -50%);
  transition: background-color 150ms var(--yz-ease);
}

.composer-effort-mark.passed { background: transparent; }

.composer-effort-thumb {
  position: absolute;
  top: 50%;
  left: var(--effort-progress);
  box-sizing: border-box;
  inline-size: var(--effort-thumb-size);
  block-size: var(--effort-thumb-size);
  border: 1px solid #24294716;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 2px 5px #20264726, 0 0 1px #2026472e;
  transform: translate(-50%, -50%);
  transition: left var(--effort-transition), transform 150ms var(--yz-ease);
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
  transform: translate(-50%, -50%) scale(1.06);
  transition-duration: 0ms, 120ms;
}
.composer-effort-slider.dragging .composer-effort-fill { transition-duration: 0ms; }
.composer-effort-slider:has(.composer-effort-input:focus-visible) .composer-effort-thumb {
  outline: 2px solid var(--picker-accent);
  outline-offset: 2px;
}

:root[data-motion='reduced'] .composer-effort-thumb,
:root[data-motion='reduced'] .composer-effort-mark,
:root[data-motion='reduced'] .composer-effort-fill {
  transition: none;
  animation: none;
}
:root[data-motion='reduced'] .composer-effort-particles { animation-play-state: paused; }
:root[data-motion='reduced'] .composer-effort-particles::before { content: none; }

@media (prefers-reduced-motion: reduce) {
  .composer-effort-slider :is(.composer-effort-thumb, .composer-effort-mark, .composer-effort-fill) {
    transition: none;
    animation: none;
  }
  .composer-effort-particles { animation-play-state: paused; }
  .composer-effort-particles::before { content: none; }
}
</style>
