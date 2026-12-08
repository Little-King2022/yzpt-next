<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { RecordView } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import { preprocessingTitle } from '../app/tools'

const props = defineProps<{ record: RecordView }>()
const provenance = computed(
  () =>
    props.record.data.meta?.provenance as
      | {
          tool?: string
          diagnostics?: {
            method: TextKey
            output_quantity?: TextKey
            point_count?: number
            rmse_pixels?: number
            max_error_pixels?: number
            control_hull_fraction?: number
            degrees_of_freedom?: number
            residuals?: { id: string; pixels: number }[]
            bands?: Record<string, number>[]
          }
        }
      | undefined,
)
const title = computed(() => preprocessingTitle(provenance.value?.tool))
const metrics = computed(() => provenance.value?.diagnostics)
const metricsPerBand: Record<string, TextKey> = {
  valid_pixels: 'validPixels',
  gain: 'correctionGain',
  offset: 'correctionOffset',
  fit_rmse: 'fitError',
  observed_dark: 'observedDark',
  dark_percentile: 'darkPercentile',
  dark_reflectance: 'assumedDark',
  path_reflectance: 'darkPath',
  extrapolated_pixels: 'extrapolatedPixels',
  below_zero: 'belowZero',
  above_one: 'aboveOne',
  invalid_result_pixels: 'invalidResultPixels',
}
const page = ref(0)
watch(
  () => props.record.id,
  () => {
    page.value = 0
  },
)
const residuals = computed(() =>
  metrics.value?.residuals?.slice(page.value * 20, page.value * 20 + 20),
)
const display = (value?: number) =>
  value === undefined
    ? '—'
    : new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 6 }).format(value)
</script>
<template>
  <section v-if="metrics && title" class="inspector-section correction-quality">
    <h3>{{ t('correctionQuality') }}</h3>
    <dl class="property-list">
      <dt>{{ t('provenanceTool') }}</dt>
      <dd>{{ title }}</dd>
      <dt>{{ t('correctionMethod') }}</dt>
      <dd>{{ t(metrics.method) }}</dd>
      <template v-if="metrics.output_quantity"
        ><dt>{{ t('outputQuantity') }}</dt>
        <dd>{{ t(metrics.output_quantity) }}</dd></template
      >
      <template v-if="metrics.point_count !== undefined">
        <dt>{{ t('controlPoints') }}</dt>
        <dd>{{ metrics.point_count }}</dd>
        <dt>{{ t('degreesOfFreedom') }}</dt>
        <dd>{{ metrics.degrees_of_freedom }}</dd>
        <dt>{{ t('fitError') }}</dt>
        <dd>{{ display(metrics.rmse_pixels) }} px</dd>
        <dt>{{ t('maxResidual') }}</dt>
        <dd>{{ display(metrics.max_error_pixels) }} px</dd>
        <dt>{{ t('controlCoverage') }}</dt>
        <dd>{{ display((metrics.control_hull_fraction || 0) * 100) }}%</dd>
      </template>
    </dl>
    <details v-if="metrics.residuals?.length">
      <summary>{{ t('residual') }}</summary>
      <table class="mini-table">
        <thead>
          <tr>
            <th>{{ t('point_id') }}</th>
            <th>{{ t('residual') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, k) in residuals" :key="row.id">
            <th scope="row" :title="row.id">{{ page * 20 + k + 1 }}</th>
            <td>{{ display(row.pixels) }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="metrics.residuals.length > 20" class="button-row">
        <button class="button" :disabled="page === 0" @click="page--">
          {{ t('previousPage') }}</button
        ><span>{{ page + 1 }} / {{ Math.ceil(metrics.residuals.length / 20) }}</span>
        <button
          class="button"
          :disabled="(page + 1) * 20 >= metrics.residuals.length"
          @click="page++"
        >
          {{ t('nextPage') }}
        </button>
      </div>
    </details>
    <details v-for="(band, index) in metrics.bands" :key="index">
      <summary>{{ t('band') }} {{ band.source_band || index + 1 }}</summary>
      <dl class="property-list">
        <template v-for="(label, key) in metricsPerBand" :key="key"
          ><template v-if="band[key] !== undefined"
            ><dt>{{ t(label) }}</dt>
            <dd>{{ display(band[key]) }}</dd></template
          ></template
        >
        <template v-for="key in ['xa', 'xb', 'xc']" :key="key"
          ><template v-if="band[key] !== undefined"
            ><dt>{{ key }}</dt>
            <dd>{{ display(band[key]) }}</dd></template
          ></template
        >
      </dl>
    </details>
  </section>
</template>
<style scoped>
summary {
  cursor: pointer;
  padding: 4px 0;
  color: var(--yz-accent);
}
dd {
  overflow-wrap: anywhere;
}
</style>
