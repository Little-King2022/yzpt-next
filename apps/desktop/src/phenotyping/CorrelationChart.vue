<script setup lang="ts">
import { correlationColor } from './charts'
import { numberLabel, pt } from './zh-CN'

defineProps<{
  traits: string[]
  labels: Record<string, string>
  cells: { x: string; y: string; r: number | null; p: number | null; n: number }[]
}>()
</script>
<template>
  <div class="ph-correlation" :aria-label="pt('correlation')">
    <table>
      <thead>
        <tr>
          <th />
          <th v-for="trait in traits" :key="trait">{{ labels[trait] || trait }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="y in traits" :key="y">
          <th>{{ labels[y] || y }}</th>
          <td v-for="x in traits" :key="x">
            <template
              v-for="cell in cells.filter((item) => item.x === x && item.y === y)"
              :key="`${cell.x}:${cell.y}`"
            >
              <div
                class="ph-heat-cell"
                :style="{
                  background: correlationColor(cell.r),
                  color: Math.abs(cell.r || 0) > 0.65 ? '#fff' : 'var(--yz-text)',
                }"
              >
                <strong>{{ numberLabel(cell.r, 3) }}</strong>
                <small>n = {{ cell.n }}</small>
                <span class="ph-heat-p">p = {{ numberLabel(cell.p, 4) }}</span>
              </div>
            </template>
          </td>
        </tr>
      </tbody>
    </table>
    <div class="ph-heat-legend">
      <span>−1</span><i /><span>0</span><i class="positive" /><span>1</span>
    </div>
  </div>
</template>
