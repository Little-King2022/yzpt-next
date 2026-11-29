<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { motionIsReduced, onMotionChange } from './motion'

/**
 * Two dots orbiting each other on a tilted ellipse while the agent thinks; depth is carried by
 * size, opacity and draw order. On completion they glide to the start and the corner of a
 * check mark, shrink to the stroke width, and the stroke draws through them.
 */
const props = withDefaults(defineProps<{ done?: boolean; size?: number }>(), { done: false, size: 20 })

type Point = { x: number; y: number }
type Dot = Point & { id: number; r: number; o: number }

const A: Point = { x: 5.5, y: 12.6 }
const B: Point = { x: 9.9, y: 17 }
const C: Point = { x: 18.5, y: 7.4 }
const CHECK = `M${A.x} ${A.y}L${B.x} ${B.y}L${C.x} ${C.y}`
const STROKE = 2.6
const DOT = 2.9
const ORBIT = { rx: 5.4, ry: 2, tilt: -0.32 }
const PERIOD = 1400
const GATHER = 320
const DRAW = 380

const dots = ref<Dot[]>([])
/** Visible share of the check stroke, 0–1. */
const drawn = ref(0)
let frame = 0
let origin = 0
let stopWatchingMotion: (() => void) | undefined

const lerp = (a: number, b: number, k: number) => a + (b - a) * k
const easeInOut = (k: number) => (k < 0.5 ? 4 * k * k * k : 1 - (-2 * k + 2) ** 3 / 2)
const easeOut = (k: number) => 1 - (1 - k) ** 3
const distance = (p: Point, q: Point) => Math.hypot(p.x - q.x, p.y - q.y)

function orbit(id: number, phase: number): Dot {
  const x = ORBIT.rx * Math.cos(phase)
  const y = ORBIT.ry * Math.sin(phase)
  const depth = (Math.sin(phase) + 1) / 2
  return {
    id,
    x: 12 + x * Math.cos(ORBIT.tilt) - y * Math.sin(ORBIT.tilt),
    y: 12 + x * Math.sin(ORBIT.tilt) + y * Math.cos(ORBIT.tilt),
    r: DOT * (0.68 + 0.42 * depth),
    o: 0.42 + 0.58 * depth,
  }
}

/** Back dot first so the nearer one paints on top. */
function place(phase: number) {
  const pair = [orbit(0, phase), orbit(1, phase + Math.PI)]
  dots.value = pair.sort((p, q) => p.o - q.o)
}

function spin(now: number) {
  place(((now - origin) / PERIOD) * Math.PI * 2)
  frame = requestAnimationFrame(spin)
}

function think() {
  cancelAnimationFrame(frame)
  drawn.value = 0
  if (motionIsReduced()) return place(Math.PI / 4)
  origin = performance.now()
  frame = requestAnimationFrame(spin)
}

function finish() {
  cancelAnimationFrame(frame)
  const [p, q] = [...dots.value].sort((m, n) => m.id - n.id)
  if (!p || !q || motionIsReduced()) {
    dots.value = []
    drawn.value = 1
    return
  }
  // Send each dot to the nearer anchor so their paths never cross.
  const [toP, toQ] = distance(p, A) + distance(q, B) <= distance(p, B) + distance(q, A) ? [A, B] : [B, A]
  const moves: [Dot, Point][] = [
    [p, toP],
    [q, toQ],
  ]
  const start = performance.now()
  const step = (now: number) => {
    const k = easeInOut(Math.min(1, (now - start) / GATHER))
    dots.value = moves.map(([from, to]) => ({
      id: from.id,
      x: lerp(from.x, to.x, k),
      y: lerp(from.y, to.y, k),
      r: lerp(from.r, STROKE / 2, k),
      o: lerp(from.o, 1, k),
    }))
    const d = Math.min(1, Math.max(0, (now - start - GATHER) / DRAW))
    drawn.value = easeOut(d)
    if (d < 1) frame = requestAnimationFrame(step)
    else dots.value = []
  }
  frame = requestAnimationFrame(step)
}

watch(
  () => props.done,
  (done) => (done ? finish() : think()),
)
onMounted(() => {
  if (props.done) drawn.value = 1
  else think()
  stopWatchingMotion = onMotionChange(() => {
    if (props.done) {
      cancelAnimationFrame(frame)
      dots.value = []
      drawn.value = 1
    } else think()
  })
})
onBeforeUnmount(() => {
  stopWatchingMotion?.()
  cancelAnimationFrame(frame)
})
</script>
<template>
  <svg class="thinking-orbit" viewBox="0 0 24 24" :width="size" :height="size">
    <path
      v-if="drawn > 0"
      :d="CHECK"
      pathLength="1"
      :stroke-dasharray="`${drawn} 2`"
      :stroke-width="STROKE"
    />
    <circle v-for="dot in dots" :key="dot.id" :cx="dot.x" :cy="dot.y" :r="dot.r" :opacity="dot.o" />
  </svg>
</template>
<style scoped>
.thinking-orbit {
  display: block;
  overflow: visible;
  fill: currentColor;
  transition: color 400ms ease;
}
.thinking-orbit path {
  fill: none;
  stroke: currentColor;
  stroke-linecap: round;
  stroke-linejoin: round;
}
</style>
