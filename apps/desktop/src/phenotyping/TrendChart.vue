<script setup lang="ts">
import { computed } from 'vue'
import { extent, scale, ticks, seriesColors } from './charts'
import { numberLabel, pt } from './zh-CN'

const props = defineProps<{
  points: { date: string; group: string; mean: number | null; std: number | null; n: number }[]
}>()
const dates = computed(() => [...new Set(props.points.map((point) => point.date))].sort())
const groups = computed(() => [...new Set(props.points.map((point) => point.group))])
const domain = computed(() =>
  extent(props.points.flatMap((point) => (point.mean === null ? [] : [point.mean]))),
)
const x = (date: string) =>
  dates.value.length === 1
    ? 330
    : scale(dates.value.indexOf(date), [0, Math.max(1, dates.value.length - 1)], [64, 596])
const y = (value: number) => scale(value, domain.value, [270, 24])
const valid = (group: string) =>
  props.points
    .filter((point) => point.group === group && point.mean !== null)
    .sort((a, b) => a.date.localeCompare(b.date))
const path = (group: string) =>
  valid(group)
    .map((point, index) => `${index ? 'L' : 'M'}${x(point.date)},${y(point.mean!)}`)
    .join(' ')
</script>
<template>
  <div>
    <svg class="ph-chart" viewBox="0 0 640 316" role="img" :aria-label="pt('trend')">
      <g v-for="tick in ticks(domain)" :key="tick" class="ph-chart-grid">
        <line x1="64" x2="596" :y1="y(tick)" :y2="y(tick)" />
        <text x="52" :y="y(tick) + 4" text-anchor="end">{{ numberLabel(tick, 3) }}</text>
      </g>
      <text
        v-for="date in dates"
        :key="date"
        :x="x(date)"
        y="297"
        text-anchor="middle"
        class="ph-date-tick"
      >
        {{ date.slice(0, 10) }}
      </text>
      <g
        v-for="(group, index) in groups"
        :key="group"
        :style="{ color: seriesColors[index % seriesColors.length] }"
      >
        <path :d="path(group)" fill="none" stroke="currentColor" stroke-width="2" />
        <circle
          v-for="point in valid(group)"
          :key="`${group}:${point.date}`"
          :cx="x(point.date)"
          :cy="y(point.mean!)"
          r="4"
          fill="currentColor"
          stroke="var(--yz-panel)"
          stroke-width="1.5"
        >
          <title>
            {{ group }} · {{ point.date }} · {{ pt('mean') }} {{ numberLabel(point.mean) }} · n =
            {{ point.n }}
          </title>
        </circle>
      </g>
    </svg>
    <div class="ph-chart-legend">
      <span v-for="(group, index) in groups" :key="group"
        ><i :style="{ background: seriesColors[index % seriesColors.length] }" />{{ group }}</span
      >
    </div>
  </div>
</template>
