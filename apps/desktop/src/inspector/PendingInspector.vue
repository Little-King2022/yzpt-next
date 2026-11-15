<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { acceptPending, keepCandidate } from '../app/pending'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const store = useWorkbench()
const features = computed(() => store.pending?.features || [])
const scores = computed(() =>
  features.value
    .map((feature) => feature.properties?.confidence)
    .filter((value): value is number => typeof value === 'number'),
)
const kept = computed(
  () => features.value.filter((feature) => keepCandidate(feature, store.pendingThreshold)).length,
)
const bins = computed(() => {
  const counts = Array.from({ length: 10 }, () => 0)
  for (const score of scores.value) counts[Math.min(9, Math.floor(score * 10))]++
  const max = Math.max(1, ...counts)
  return counts.map((count, index) => ({ count, height: (count / max) * 100, low: index / 10 }))
})
</script>
<template>
  <section class="inspector-section">
    <div class="stat-tiles two">
      <div class="stat-tile">
        <Icon name="sparkle" :size="16" /><strong>{{ features.length }}</strong
        ><span>{{ t('candidates') }}</span>
      </div>
      <div class="stat-tile accent">
        <Icon name="checkmark_circle" :size="16" /><strong>{{ kept }}</strong
        ><span>{{ t('kept') }}</span>
      </div>
    </div>
  </section>
  <section v-if="scores.length" class="inspector-section">
    <h3>{{ t('confidence') }}</h3>
    <div class="histogram" role="img" :aria-label="t('confidence')">
      <div
        v-for="bin in bins"
        :key="bin.low"
        class="histogram-bar"
        :class="{ dim: bin.low + 0.1 <= store.pendingThreshold }"
        :title="`${bin.low.toFixed(1)}–${(bin.low + 0.1).toFixed(1)} · ${bin.count}`"
      >
        <i :style="{ height: `${bin.height}%` }" />
      </div>
    </div>
    <div class="histogram-axis mono"><span>0</span><span>0.5</span><span>1</span></div>
    <label class="form-row">
      <span>{{ t('threshold') }}</span>
      <el-slider
        v-model="store.pendingThreshold"
        :min="0"
        :max="1"
        :step="0.05"
        :show-tooltip="false"
        :aria-label="t('threshold')"
      />
      <small class="unit mono">{{ store.pendingThreshold.toFixed(2) }}</small>
    </label>
  </section>
  <section class="inspector-section actions">
    <button class="button primary block" :disabled="!kept" @click="store.perform(acceptPending)">
      <Icon name="checkmark" :size="16" />{{ t('accept') }}
    </button>
    <button class="button block" @click="store.pending = null">
      <Icon name="dismiss" :size="16" />{{ t('discard') }}
    </button>
  </section>
</template>
