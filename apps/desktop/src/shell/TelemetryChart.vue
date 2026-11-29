<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { t } from '../app/i18n'
import {
  clampPercent,
  seriesStats,
  smoothAreaPath,
  smoothLinePath,
  type ChartPoint,
} from './telemetry'

export interface TelemetrySeries {
  id: string
  label: string
  values: number[]
  color: string
  fill?: boolean
  dashed?: boolean
  formatValue?: (index: number, value: number) => string
}

const props = withDefaults(
  defineProps<{
    series: TelemetrySeries[]
    timestamps?: number[]
    capacity?: number
    height?: number
    showStats?: boolean
  }>(),
  {
    timestamps: () => [],
    capacity: 60,
    height: 118,
    showStats: false,
  },
)

const WIDTH = 396
const PAD = { left: 32, right: 8, top: 8, bottom: 18 }
const uid = useId()
const hoverSlot = ref<number | null>(null)
const focusedSeries = ref<string | null>(null)

const plotWidth = WIDTH - PAD.left - PAD.right
const plotHeight = computed(() => Math.max(40, props.height - PAD.top - PAD.bottom))
const baselineY = computed(() => PAD.top + plotHeight.value)

const sampleCount = computed(() => {
  let maxLen = 0
  for (const item of props.series) {
    if (item.values.length > maxLen) maxLen = item.values.length
  }
  return maxLen
})

const startSlot = computed(() => Math.max(0, props.capacity - sampleCount.value))

function slotX(slot: number): number {
  const denom = Math.max(1, props.capacity - 1)
  return PAD.left + (slot / denom) * plotWidth
}

function valueY(pct: number): number {
  return PAD.top + (1 - clampPercent(pct) / 100) * plotHeight.value
}

const renderedSeries = computed(() =>
  props.series.map((item) => {
    const count = item.values.length
    const offset = Math.max(0, props.capacity - count)
    const points: ChartPoint[] = item.values.map((val, index) => ({
      x: slotX(offset + index),
      y: valueY(val),
    }))
    const last = points.at(-1) ?? null
    return {
      ...item,
      offset,
      points,
      line: smoothLinePath(points),
      area: item.fill !== false ? smoothAreaPath(points, baselineY.value) : '',
      last,
      stats: seriesStats(item.values),
      gradientId: `tm-grad-${uid}-${item.id}`,
    }
  }),
)

const primaryStats = computed(() => renderedSeries.value[0]?.stats ?? null)

const yTicks = [100, 50, 0]
const gridTicks = [100, 75, 50, 25, 0]

const activeIndex = computed(() => {
  if (hoverSlot.value === null || sampleCount.value === 0) return null
  const idx = hoverSlot.value - startSlot.value
  if (idx < 0 || idx >= sampleCount.value) return null
  return idx
})

const activeTimeLabel = computed(() => {
  if (activeIndex.value === null) return t('sysNow')
  const latestTs = props.timestamps.at(-1)
  const currentTs = props.timestamps[activeIndex.value]
  if (latestTs !== undefined && currentTs !== undefined) {
    const delta = Math.max(0, Math.round(latestTs - currentTs))
    return delta === 0 ? t('sysNow') : `-${delta}s`
  }
  const stepsAgo = sampleCount.value - 1 - activeIndex.value
  return stepsAgo === 0 ? t('sysNow') : `-${stepsAgo}s`
})

const activeX = computed(() => {
  if (activeIndex.value === null) return 0
  return slotX(startSlot.value + activeIndex.value)
})

function onPointerMove(event: PointerEvent) {
  if (sampleCount.value === 0) return
  const rect = (event.currentTarget as SVGElement).getBoundingClientRect()
  if (rect.width <= 0) return
  const svgX = ((event.clientX - rect.left) / rect.width) * WIDTH
  const ratio = Math.max(0, Math.min(1, (svgX - PAD.left) / plotWidth))
  const rawSlot = Math.round(ratio * Math.max(1, props.capacity - 1))
  const clampedSlot = Math.max(startSlot.value, Math.min(props.capacity - 1, rawSlot))
  hoverSlot.value = clampedSlot
}

function onPointerLeave() {
  hoverSlot.value = null
}

function formatReadout(item: (typeof renderedSeries.value)[number], idx: number | null): string {
  const realIdx = idx === null ? item.values.length - 1 : idx - (sampleCount.value - item.values.length)
  if (realIdx < 0 || realIdx >= item.values.length) return '—'
  const val = item.values[realIdx]
  if (item.formatValue) return item.formatValue(realIdx, val)
  return `${val.toFixed(1)}%`
}

function activePointFor(item: (typeof renderedSeries.value)[number]): ChartPoint | null {
  if (activeIndex.value === null) return null
  const realIdx = activeIndex.value - (sampleCount.value - item.values.length)
  if (realIdx < 0 || realIdx >= item.points.length) return null
  return item.points[realIdx]
}
</script>

<template>
  <div class="tm-chart">
    <div class="tm-chart-head">
      <div class="tm-chart-legend">
        <span
          v-for="item in renderedSeries"
          :key="item.id"
          class="tm-legend-item"
          :class="{ dimmed: focusedSeries !== null && focusedSeries !== item.id }"
          @pointerenter="focusedSeries = item.id"
          @pointerleave="focusedSeries = null"
        >
          <i class="tm-legend-swatch" :class="{ dashed: item.dashed }" :style="{ '--swatch': item.color }" />
          <span class="tm-legend-label">{{ item.label }}</span>
          <strong class="tm-legend-val mono">{{ formatReadout(item, activeIndex) }}</strong>
        </span>
      </div>
      <div class="tm-chart-meta mono">
        <template v-if="activeIndex !== null">
          <span class="tm-time-badge">{{ activeTimeLabel }}</span>
        </template>
        <template v-else-if="showStats && primaryStats">
          <span>{{ t('sysAverage') }} {{ primaryStats.avg.toFixed(0) }}%</span>
          <span>{{ t('sysPeak') }} {{ primaryStats.peak.toFixed(0) }}%</span>
        </template>
      </div>
    </div>

    <svg
      class="tm-svg"
      :viewBox="`0 0 ${WIDTH} ${height}`"
      role="img"
      :aria-label="t('sysMonitor')"
      @pointermove="onPointerMove"
      @pointerleave="onPointerLeave"
    >
      <defs>
        <linearGradient
          v-for="item in renderedSeries"
          :key="item.gradientId"
          :id="item.gradientId"
          x1="0"
          y1="0"
          x2="0"
          y2="1"
        >
          <stop offset="0%" :stop-color="item.color" stop-opacity="0.24" />
          <stop offset="72%" :stop-color="item.color" stop-opacity="0.04" />
          <stop offset="100%" :stop-color="item.color" stop-opacity="0" />
        </linearGradient>
      </defs>

      <g class="tm-grid">
        <line
          v-for="tick in gridTicks"
          :key="`g-${tick}`"
          :class="{ major: tick === 0 || tick === 100 }"
          :x1="PAD.left"
          :x2="WIDTH - PAD.right"
          :y1="valueY(tick)"
          :y2="valueY(tick)"
        />
        <text
          v-for="tick in yTicks"
          :key="`y-${tick}`"
          class="tm-axis-text"
          :x="PAD.left - 6"
          :y="valueY(tick) + 3.5"
          text-anchor="end"
        >
          {{ tick }}%
        </text>
        <text class="tm-axis-text" :x="PAD.left" :y="height - 4">-{{ capacity }}s</text>
        <text class="tm-axis-text" :x="PAD.left + plotWidth / 2" :y="height - 4" text-anchor="middle">
          -{{ Math.round(capacity / 2) }}s
        </text>
        <text class="tm-axis-text" :x="WIDTH - PAD.right" :y="height - 4" text-anchor="end">
          {{ t('sysNow') }}
        </text>
      </g>

      <g
        v-for="item in renderedSeries"
        :key="`s-${item.id}`"
        class="tm-series"
        :class="{ dimmed: focusedSeries !== null && focusedSeries !== item.id }"
      >
        <path v-if="item.area" class="tm-area" :d="item.area" :fill="`url(#${item.gradientId})`" />
        <path
          v-if="item.line"
          class="tm-line"
          :class="{ dashed: item.dashed }"
          :d="item.line"
          :stroke="item.color"
        />
        <g v-if="activeIndex === null && item.last">
          <circle class="tm-live-halo" :cx="item.last.x" :cy="item.last.y" r="4.5" :fill="item.color" />
          <circle class="tm-live-dot" :cx="item.last.x" :cy="item.last.y" r="2.2" :fill="item.color" />
        </g>
      </g>

      <g v-if="activeIndex !== null" class="tm-scrub">
        <line class="tm-crosshair" :x1="activeX" :x2="activeX" :y1="PAD.top" :y2="baselineY" />
        <template v-for="item in renderedSeries" :key="`p-${item.id}`">
          <circle
            v-if="activePointFor(item)"
            class="tm-scrub-halo"
            :cx="activePointFor(item)!.x"
            :cy="activePointFor(item)!.y"
            r="5.5"
            :fill="item.color"
          />
          <circle
            v-if="activePointFor(item)"
            class="tm-scrub-dot"
            :cx="activePointFor(item)!.x"
            :cy="activePointFor(item)!.y"
            r="2.8"
            :fill="item.color"
          />
        </template>
      </g>
    </svg>
  </div>
</template>

<style scoped>
.tm-chart {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.tm-chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 18px;
}
.tm-chart-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.tm-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--yz-muted);
  cursor: default;
  transition: opacity 140ms var(--yz-ease);
}
.tm-legend-item.dimmed {
  opacity: 0.35;
}
.tm-legend-swatch {
  display: inline-block;
  width: 9px;
  height: 2.5px;
  border-radius: 2px;
  background: var(--swatch);
}
.tm-legend-swatch.dashed {
  background: repeating-linear-gradient(
    90deg,
    var(--swatch) 0 3px,
    transparent 3px 5px
  );
}
.tm-legend-val {
  color: var(--yz-text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.tm-chart-meta {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 10.5px;
  color: var(--yz-faint);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.tm-time-badge {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--yz-hover);
  color: var(--yz-text);
  font-weight: 600;
}
.tm-svg {
  width: 100%;
  height: auto;
  display: block;
  overflow: visible;
  user-select: none;
}
.tm-grid line {
  stroke: var(--yz-border);
  stroke-width: 0.75;
  stroke-dasharray: 2 3;
  opacity: 0.75;
}
.tm-grid line.major {
  stroke-dasharray: none;
  opacity: 0.9;
}
.tm-axis-text {
  fill: var(--yz-faint);
  font-size: 9.5px;
  font-family: var(--yz-mono);
  font-variant-numeric: tabular-nums;
}
.tm-series {
  transition: opacity 140ms var(--yz-ease);
}
.tm-series.dimmed {
  opacity: 0.2;
}
.tm-line {
  fill: none;
  stroke-width: 1.75;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.tm-line.dashed {
  stroke-width: 1.4;
  stroke-dasharray: 3.5 3;
}
.tm-live-halo {
  opacity: 0.22;
}
.tm-live-dot {
  stroke: var(--yz-panel);
  stroke-width: 1;
}
.tm-crosshair {
  stroke: var(--yz-border-strong);
  stroke-width: 1;
  stroke-dasharray: 2.5 2.5;
}
.tm-scrub-halo {
  opacity: 0.22;
}
.tm-scrub-dot {
  stroke: var(--yz-panel);
  stroke-width: 1.4;
}
</style>
