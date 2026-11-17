<script setup lang="ts">
import { computed } from 'vue'
import { numberLabel, pt } from './zh-CN'
import { scale, ticks } from './charts'

const props = defineProps<{
  groups: { label: string; count: number; mean: number | null; std: number | null }[]
}>()
const height = computed(() => Math.max(120, props.groups.length * 34 + 50))
const domain = computed<[number, number]>(() => {
  const values = props.groups.map((group) => group.mean || 0)
  return [
    values.reduce((min, value) => Math.min(min, value), 0),
    values.reduce((max, value) => Math.max(max, value), 0) || 1,
  ]
})
const x = (value: number) => scale(value, domain.value, [145, 490])
</script>
<template>
  <svg
    class="ph-chart ph-distribution-chart"
    :viewBox="`0 0 640 ${height}`"
    role="img"
    :aria-label="pt('distribution')"
  >
    <g v-for="tick in ticks(domain)" :key="tick" class="ph-chart-grid">
      <line :x1="x(tick)" :x2="x(tick)" y1="12" :y2="height - 30" />
      <text :x="x(tick)" :y="height - 10" text-anchor="middle">{{ numberLabel(tick, 3) }}</text>
    </g>
    <g v-for="(group, index) in groups" :key="group.label">
      <text x="133" :y="index * 34 + 28" text-anchor="end">
        {{ group.label.length > 17 ? `${group.label.slice(0, 16)}…` : group.label }}
        <title>{{ group.label }}</title>
      </text>
      <rect
        v-if="group.mean !== null"
        :x="Math.min(x(0), x(group.mean))"
        :y="index * 34 + 16"
        :width="Math.abs(x(group.mean) - x(0))"
        height="17"
        rx="3"
        :fill="group.mean < 0 ? '#6588ba' : '#278e75'"
        opacity="0.84"
      >
        <title>
          {{ group.label }} · {{ pt('mean') }} {{ numberLabel(group.mean) }} · {{ pt('std') }}
          {{ numberLabel(group.std) }} · n = {{ group.count }}
        </title>
      </rect>
      <text x="565" :y="index * 34 + 28" text-anchor="end">{{ numberLabel(group.mean) }}</text>
      <text x="625" :y="index * 34 + 28" text-anchor="end">n = {{ group.count }}</text>
    </g>
  </svg>
</template>
