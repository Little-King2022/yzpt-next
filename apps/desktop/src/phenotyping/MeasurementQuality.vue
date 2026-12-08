<script setup lang="ts">
import { computed } from 'vue'
import Icon from '../app/Icon.vue'
import type { Measurement } from './data'
import { measurementQuality, type QualityState } from './quality'
import { phenotypeZh, pt } from './zh-CN'

const props = defineProps<{ row: Measurement }>()
const emit = defineEmits<{ details: [trigger: HTMLElement] }>()
const quality = computed(() => measurementQuality(props.row))
const labels: Record<QualityState, keyof typeof phenotypeZh> = {
  passed: 'passed', missing: 'qualityMissing', review: 'qualityReview',
  unverified: 'notValidated', info: 'qualityInformation',
}
const icons: Record<QualityState, string> = {
  passed: 'checkmark', missing: 'subtract', review: 'warning', unverified: 'info', info: 'info',
}
function openDetails(event: MouseEvent) {
  if (quality.value.hasDetails && event.currentTarget instanceof HTMLElement)
    emit('details', event.currentTarget)
}
</script>

<template>
  <component
    :is="quality.hasDetails ? 'button' : 'span'"
    :type="quality.hasDetails ? 'button' : undefined"
    class="ph-quality quality-summary"
    :class="[`quality-${quality.state}`, { 'quality-action': quality.hasDetails }]"
    :aria-label="quality.hasDetails ? `${pt('qualityDetails')} · ${row.plot_code} · ${row.trait_label} · ${pt(labels[quality.state])}` : undefined"
    @click="openDetails"
  >
    <Icon :name="icons[quality.state]" :size="12" />
    <span>{{ pt(labels[quality.state]) }}</span>
    <span v-if="quality.count" class="quality-count">{{ quality.count }}</span>
  </component>
</template>

<style scoped>
.quality-summary {
  border: 0;
  font: inherit;
  font-size: 11px;
  line-height: 1.5;
}
.quality-action { cursor: pointer; }
.quality-action:hover { box-shadow: inset 0 0 0 1px currentColor; }
.quality-action:focus-visible { outline: 2px solid var(--yz-accent); outline-offset: 2px; }
.quality-review { color: #94651c; background: #b18a2817; }
.quality-missing { color: var(--yz-muted); background: var(--yz-subtle); }
.quality-unverified, .quality-info { color: var(--yz-muted); background: var(--yz-subtle); }
.quality-count { padding-left: 4px; border-left: 1px solid currentColor; font-variant-numeric: tabular-nums; }
</style>
