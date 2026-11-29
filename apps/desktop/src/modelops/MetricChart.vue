<script setup lang="ts">
import { computed, ref } from 'vue'
import { formatNumber } from './zh-CN'

/** One validation metric over epochs: a single 2px line, recessive axes, hover readout. */
const props = defineProps<{ points: { x: number; y: number }[]; label: string }>()
const WIDTH = 520,
  HEIGHT = 160,
  PAD = { left: 40, right: 12, top: 10, bottom: 22 }
const hover = ref<number | null>(null)
const bounds = computed(() => {
  const xs = props.points.map((point) => point.x)
  const ys = props.points.map((point) => point.y)
  const minY = Math.min(...ys),
    maxY = Math.max(...ys)
  const span = maxY - minY || Math.abs(maxY) || 1
  return {
    minX: Math.min(...xs),
    maxX: Math.max(...xs, Math.min(...xs) + 1),
    minY: minY - span * 0.08,
    maxY: maxY + span * 0.08,
  }
})
const x = (value: number) =>
  PAD.left +
  ((value - bounds.value.minX) / (bounds.value.maxX - bounds.value.minX)) *
    (WIDTH - PAD.left - PAD.right)
const y = (value: number) =>
  PAD.top +
  (1 - (value - bounds.value.minY) / (bounds.value.maxY - bounds.value.minY)) *
    (HEIGHT - PAD.top - PAD.bottom)
const path = computed(() =>
  props.points
    .map((point, index) => `${index ? 'L' : 'M'}${x(point.x).toFixed(1)},${y(point.y).toFixed(1)}`)
    .join(''),
)
const areaPath = computed(() => {
  if (props.points.length < 2) return ''
  const baseline = HEIGHT - PAD.bottom
  return `${path.value}L${x(props.points.at(-1)!.x).toFixed(1)},${baseline}L${x(props.points[0]!.x).toFixed(1)},${baseline}Z`
})
const gradientId = `metric-grad-${Math.random().toString(36).slice(2, 9)}`
const ticks = computed(() => {
  const { minY, maxY } = bounds.value
  return [minY, (minY + maxY) / 2, maxY]
})
function move(event: PointerEvent) {
  const box = (event.currentTarget as SVGElement).getBoundingClientRect()
  const position = ((event.clientX - box.left) / box.width) * WIDTH
  let best = 0
  props.points.forEach((point, index) => {
    if (Math.abs(x(point.x) - position) < Math.abs(x(props.points[best].x) - position)) best = index
  })
  hover.value = best
}
const active = computed(() => (hover.value === null ? null : props.points[hover.value]))
</script>

<template>
  <figure class="metric-chart">
    <figcaption>
      <span>{{ label }}</span>
      <span v-if="active" class="readout">{{ active.x }} · {{ formatNumber(active.y, 4) }}</span>
      <span v-else-if="points.length" class="readout"
        >{{ points.at(-1)!.x }} · {{ formatNumber(points.at(-1)!.y, 4) }}</span
      >
    </figcaption>
    <svg
      v-if="points.length > 1"
      :viewBox="`0 0 ${WIDTH} ${HEIGHT}`"
      role="img"
      :aria-label="label"
      @pointermove="move"
      @pointerleave="hover = null"
    >
      <defs>
        <linearGradient :id="gradientId" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="var(--yz-data, var(--yz-accent))" stop-opacity="0.22" />
          <stop offset="100%" stop-color="var(--yz-data, var(--yz-accent))" stop-opacity="0.01" />
        </linearGradient>
      </defs>
      <g class="grid">
        <line
          v-for="tick in ticks"
          :key="tick"
          :x1="PAD.left"
          :x2="WIDTH - PAD.right"
          :y1="y(tick)"
          :y2="y(tick)"
        />
        <text
          v-for="tick in ticks"
          :key="'l' + tick"
          :x="PAD.left - 6"
          :y="y(tick) + 4"
          text-anchor="end"
        >
          {{ formatNumber(tick, 3) }}
        </text>
        <text :x="PAD.left" :y="HEIGHT - 6">{{ bounds.minX }}</text>
        <text :x="WIDTH - PAD.right" :y="HEIGHT - 6" text-anchor="end">{{ points.at(-1)!.x }}</text>
      </g>
      <path class="area" :d="areaPath" :fill="`url(#${gradientId})`" />
      <path class="line" :d="path" />
      <g v-if="active">
        <line
          class="cross"
          :x1="x(active.x)"
          :x2="x(active.x)"
          :y1="PAD.top"
          :y2="HEIGHT - PAD.bottom"
        />
        <circle class="marker" :cx="x(active.x)" :cy="y(active.y)" r="4" />
      </g>
    </svg>
  </figure>
</template>

<style scoped>
.metric-chart {
  margin: 0;
  display: grid;
  gap: 6px;
  min-width: 0;
  padding: 10px 11px 8px;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  background: var(--yz-bg);
  box-shadow: 0 1px 2px rgb(15 23 42 / 4%);
}
figcaption {
  display: flex;
  justify-content: space-between;
  font-size: var(--yz-fs-sm);
  color: var(--yz-text);
}
.readout {
  color: var(--yz-muted);
  font-variant-numeric: tabular-nums;
}
svg {
  width: 100%;
  height: auto;
}
.grid line {
  stroke: var(--yz-border);
  stroke-width: 1;
}
.grid text {
  fill: var(--yz-muted);
  font-size: 10px;
}
.line {
  fill: none;
  stroke: var(--yz-data, var(--yz-accent));
  stroke-width: 2;
  stroke-linejoin: round;
  stroke-linecap: round;
}
.cross {
  stroke: var(--yz-border-strong);
  stroke-dasharray: 3 3;
}
.marker {
  fill: var(--yz-data, var(--yz-accent));
  stroke: var(--yz-panel);
  stroke-width: 2;
}
</style>
