<script setup lang="ts">
import { computed } from 'vue'
import type { Collection } from '../stores/workbench'
import { pt } from './zh-CN'

const props = defineProps<{ snapshot: Collection }>()
type Position = [number, number]

const path = computed(() => {
  const geometry = props.snapshot.features[0]?.geometry
  if (!geometry) return ''
  const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates
  const rings = (polygons as Position[][][]).flat()
  const points = rings.flat()
  if (!points.length) return ''
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const [x, y] of points) {
    minX = Math.min(minX, x)
    minY = Math.min(minY, y)
    maxX = Math.max(maxX, x)
    maxY = Math.max(maxY, y)
  }
  const width = maxX - minX, height = maxY - minY
  if (!width || !height || !Number.isFinite(width + height)) return ''
  const scale = Math.min(216 / width, 104 / height)
  const left = (240 - width * scale) / 2, top = (128 - height * scale) / 2
  return rings.map((ring) => 'M' + ring.map(([x, y]) =>
    `${((x - minX) * scale + left).toFixed(2)},${((maxY - y) * scale + top).toFixed(2)}`,
  ).join(' L') + ' Z').join(' ')
})
</script>

<template>
  <section v-if="path" class="ph-card ph-frozen-boundary">
    <header><h2>{{ pt('frozenBoundary') }}</h2><small class="mono">{{ snapshot.revision }}</small></header>
    <svg viewBox="0 0 240 128" role="img" :aria-label="pt('frozenBoundary')">
      <path :d="path" fill-rule="evenodd" />
    </svg>
    <details class="ph-card-content">
      <summary>CRS</summary>
      <code>{{ snapshot.crs }}</code>
    </details>
  </section>
</template>

<style scoped>
.ph-frozen-boundary svg {
  display: block;
  width: min(100%, 320px);
  margin: 8px auto;
}
.ph-frozen-boundary path {
  fill: var(--yz-selected);
  stroke: var(--yz-accent);
  stroke-width: 1.5;
}
.ph-frozen-boundary code {
  overflow-wrap: anywhere;
}
</style>
