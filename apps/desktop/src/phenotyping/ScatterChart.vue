<script setup lang="ts">
import { computed } from 'vue'
import { extent, scale, ticks } from './charts'
import { numberLabel, pt } from './zh-CN'

const props = defineProps<{
  points: { plot_code: string; actual: number; predicted: number; residual: number }[]
}>()
const domain = computed(() =>
  extent(props.points.flatMap((point) => [point.actual, point.predicted])),
)
const x = (value: number) => scale(value, domain.value, [64, 596])
const y = (value: number) => scale(value, domain.value, [278, 24])
</script>
<template>
  <svg class="ph-chart" viewBox="0 0 640 330" role="img" :aria-label="pt('regression')">
    <g v-for="tick in ticks(domain)" :key="tick" class="ph-chart-grid">
      <line x1="64" x2="596" :y1="y(tick)" :y2="y(tick)" />
      <text x="52" :y="y(tick) + 4" text-anchor="end">{{ numberLabel(tick, 3) }}</text>
      <text :x="x(tick)" y="299" text-anchor="middle">{{ numberLabel(tick, 3) }}</text>
    </g>
    <line class="ph-identity" x1="64" y1="278" x2="596" y2="24" />
    <circle
      v-for="(point, index) in points"
      :key="index"
      class="ph-scatter-dot"
      :cx="x(point.actual)"
      :cy="y(point.predicted)"
      r="4"
    >
      <title>
        {{ point.plot_code }} · {{ pt('actual') }} {{ numberLabel(point.actual) }} ·
        {{ pt('predicted') }} {{ numberLabel(point.predicted) }} · {{ pt('residual') }}
        {{ numberLabel(point.residual) }}
      </title>
    </circle>
    <text x="330" y="324" class="ph-axis-label" text-anchor="middle">{{ pt('actual') }}</text>
    <text transform="translate(17 152) rotate(-90)" class="ph-axis-label" text-anchor="middle">
      {{ pt('predicted') }}
    </text>
  </svg>
</template>
