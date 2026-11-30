<script setup lang="ts">
import { ref } from 'vue'
import type { PetMotion } from './activity'
import { usePetPlay } from './petPlay'
const props = defineProps<{ motion: PetMotion; rail?: boolean; dragging?: boolean }>()
const sprite = ref<HTMLElement>()
const { pose, gaze, gestureMs, greet, finishWalkLeg } = usePetPlay(sprite, props)
</script>

<template>
  <button type="button" class="pet-button" :data-pose="pose"
    :style="gestureMs ? { '--pet-gesture-duration': gestureMs + 'ms' } : undefined"
    @animationend.self="finishWalkLeg" @click="greet">
    <span ref="sprite" class="bot-sprite" :data-motion="motion" aria-hidden="true"
      :style="pose === 'gaze' && gaze !== null ? {
        backgroundPositionX: 'calc(-' + (gaze % 8) + ' * var(--cell))',
        backgroundPositionY: gaze < 8 ? '90%' : '100%',
      } : undefined" />
  </button>
</template>

<style scoped>
.pet-button {
  --pet-sheet: url('../../../../resources/pets/xiaosui/seedy-spritesheet-v10.c613f3fce1.webp');
  position: relative;
  display: grid;
  place-items: center;
  width: fit-content;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  cursor: pointer;
  pointer-events: auto;
  user-select: none;
}
@property --pet-walk-progress {
  syntax: '<number>';
  inherits: false;
  initial-value: 0;
}
@property --pet-walk-frame {
  syntax: '<integer>';
  inherits: true;
  initial-value: 0;
}
.pet-button:is([data-pose='walk-right'], [data-pose='walk-left'], [data-pose='salute']) {
  --pet-trip: max(0px, min(calc(var(--pet-width, 64px) * 0.8125), calc(100cqi - var(--pet-width, 64px))));
}
.pet-button[data-pose='salute'] { translate: var(--pet-trip) 0; }
.pet-button[data-pose='walk-right'] {
  translate: calc(var(--pet-trip) * var(--pet-walk-progress)) 0;
}
.pet-button[data-pose='walk-left'] {
  --pet-walk-duration: 4.05s;
  translate: calc(var(--pet-trip) * (1 - var(--pet-walk-progress))) 0;
}
.pet-button:is([data-pose='walk-right'], [data-pose='walk-left']) {
  animation: pet-amble var(--pet-walk-duration, 3.7s) cubic-bezier(.30, .18, .63, .85) both;
}
/* Four atlas frames per footfall. Shorter first and last steps leave time to shift weight. */
@keyframes pet-amble {
  0%, 3%     { --pet-walk-progress: 0;    --pet-walk-frame: 0; }
  19%        { --pet-walk-progress: .06;  --pet-walk-frame: 4; }
  32%        { --pet-walk-progress: .18;  --pet-walk-frame: 8; }
  42%        { --pet-walk-progress: .34;  --pet-walk-frame: 12; }
  51%        { --pet-walk-progress: .52;  --pet-walk-frame: 16; }
  61%        { --pet-walk-progress: .68;  --pet-walk-frame: 20; }
  71%        { --pet-walk-progress: .82;  --pet-walk-frame: 24; }
  83%        { --pet-walk-progress: .94;  --pet-walk-frame: 28; }
  97%, 100%  { --pet-walk-progress: 1;    --pet-walk-frame: 32; }
}
/* Seedy has eight 192 × 208 cells per row. Several rows end with transparent cells. */
.bot-sprite {
  --cell: var(--pet-width, 64px);
  display: block;
  width: var(--cell);
  aspect-ratio: 192 / 208;
  flex: none;
  background: var(--pet-sheet) no-repeat;
  background-size: 800% 1100%;
  image-rendering: pixelated;
}
[data-pose='rest'] .bot-sprite {
  animation: pet-blink 5.6s steps(1, end) infinite;
}
[data-pose='walk-right'] .bot-sprite, [data-pose='walk-left'] .bot-sprite {
  background-position-y: 10%;
  background-position-x: calc(-1 * var(--cell) * mod(var(--pet-walk-frame), 8));
}
[data-pose='walk-left'] .bot-sprite { background-position-y: 20%; }
[data-pose='wave'] .bot-sprite, [data-pose='salute'] .bot-sprite {
  --frames: 4;
  background-position-y: 30%;
  animation: pet-frames 550ms steps(4, end) infinite;
}
[data-pose='hop'] .bot-sprite {
  --frames: 5;
  background-position-y: 40%;
  animation: pet-frames 800ms steps(5, end) infinite;
}
[data-pose='peek'] .bot-sprite { animation: pet-peek 1650ms steps(1, end) both; }
@keyframes pet-peek {
  0%, 100% { background-position: 0 0; }
  12%, 40% { background-position: calc(-3 * var(--cell)) 90%; }
  52%, 84% { background-position: calc(-5 * var(--cell)) 100%; }
}
@keyframes pet-frames {
  from { background-position-x: 0; }
  to { background-position-x: calc(-1 * var(--frames) * var(--cell)); }
}
.bot-sprite[data-motion='thinking'] {
  background-position-y: 60%;
  animation: pet-six-frames 2.1s steps(6, end) infinite;
}
.bot-sprite[data-motion='working'] {
  background-position-y: 70%;
  animation: pet-six-frames 1.05s steps(6, end) infinite;
}
.bot-sprite[data-motion='completed'] {
  background-position-y: 80%;
  animation: pet-celebrate 1.2s steps(1, end) both;
}
@keyframes pet-blink {
  0%, 56%, 64%, 100% { background-position-x: 0; }
  58% { background-position-x: calc(-1 * var(--cell)); }
  61% { background-position-x: calc(-2 * var(--cell)); }
  90% { background-position-x: calc(-6 * var(--cell)); }
}
@keyframes pet-six-frames {
  from { background-position-x: 0; }
  to { background-position-x: calc(-6 * var(--cell)); }
}
@keyframes pet-celebrate {
  0% { background-position-x: 0; }
  17%, 90%, 100% { background-position-x: calc(-1 * var(--cell)); }
  34% { background-position-x: calc(-2 * var(--cell)); }
  53% { background-position-x: calc(-3 * var(--cell)); }
  64% { background-position-x: calc(-4 * var(--cell)); }
  80% { background-position-x: calc(-5 * var(--cell)); }
}
:root[data-motion='reduced'] .bot-sprite {
  animation: none;
}
:root[data-motion='reduced'] .bot-sprite[data-motion='thinking'] { background-position-x: calc(-2 * var(--cell)); }
:root[data-motion='reduced'] .bot-sprite[data-motion='completed'] { background-position-x: calc(-1 * var(--cell)); }
</style>
<style scoped src="./pet-idle.css"></style>
