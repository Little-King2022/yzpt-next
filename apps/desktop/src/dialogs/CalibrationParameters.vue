<script setup lang="ts">
import { computed } from 'vue'
import YSelect from '../ui/YSelect.vue'
import { t, type TextKey } from '../app/i18n'
import type { CorrectionDraft, CoefficientKey } from '../app/corrections'
import type { BandInfo } from '../map/raster'
import type { components } from '../api/schema'

const props = defineProps<{
  mode: 'radiometric' | 'atmospheric'
  bands: BandInfo[]
  header?: components['schemas']['CalibrationHeader']
}>()
const state = defineModel<CorrectionDraft>({ required: true })
const emit = defineEmits<{ edited: [] }>()
const options = (keys: TextKey[]) => keys.map((value) => ({ value, label: t(value) }))
const quantity = computed(() => (state.value.method === 'dos1' ? 'toa_reflectance' : 'radiance'))
const titles: Record<CoefficientKey, string> = {
  gains: t('correctionGain'),
  offsets: t('correctionOffset'),
  xa: 'xa',
  xb: 'xb',
  xc: 'xc',
}
const columns = computed<CoefficientKey[]>(() =>
  props.mode === 'radiometric' ? ['gains', 'offsets'] : ['xa', 'xb', 'xc'],
)
function methodChanged() {
  state.value.inputQuantity = ''
  emit('edited')
}
function addPanel() {
  state.value.panels.push({ dn: [], reflectance: [] })
  emit('edited')
}
const imageCalibration = computed(() => {
  const bands = props.header?.bands.filter((b) => b.colorinterp !== 'alpha') || []
  if (!bands.some((b) => b.scale !== 1 || b.offset !== 0)) return null
  const gains: number[] = [],
    offsets: number[] = []
  for (const band of bands) {
    if (band.scale === null || band.scale <= 0 || band.offset === null) return null
    gains.push(band.scale)
    offsets.push(band.offset)
  }
  return { gains, offsets }
})
function useImageCalibration() {
  if (!imageCalibration.value) return
  state.value.coefficients.gains = [...imageCalibration.value.gains]
  state.value.coefficients.offsets = [...imageCalibration.value.offsets]
  emit('edited')
}
function removePanel(index: number) {
  state.value.panels.splice(index, 1)
  emit('edited')
}
</script>
<template>
  <label class="field"
    ><span>{{ t('correctionMethod') }}</span>
    <YSelect
      v-model="state.method"
      :options="
        options(
          mode === 'radiometric'
            ? ['gain_offset', 'empirical_line']
            : ['dos1', 'sixs_coefficients'],
        )
      "
      :aria-label="t('correctionMethod')"
      @change="methodChanged"
    />
  </label>
  <label v-if="state.method === 'gain_offset'" class="field"
    ><span>{{ t('outputQuantity') }}</span>
    <YSelect
      v-model="state.outputQuantity"
      :options="options(['radiance', 'toa_reflectance', 'surface_reflectance'])"
      :aria-label="t('outputQuantity')"
      @change="emit('edited')"
    />
  </label>
  <button
    v-if="state.method === 'gain_offset' && imageCalibration"
    class="button"
    @click="useImageCalibration"
  >
    {{ t('useImageCalibration') }}
  </button>
  <label v-if="mode === 'atmospheric'" class="field"
    ><span>{{ t('inputQuantity') }}</span>
    <YSelect
      v-model="state.inputQuantity"
      :options="options([quantity])"
      :aria-label="t('inputQuantity')"
      @change="emit('edited')"
    />
  </label>
  <template v-if="state.method === 'dos1'">
    <label class="field"
      ><span>{{ t('darkPercentile') }}</span
      ><input
        v-model.number="state.darkPercentile"
        type="number"
        min="0"
        max="5"
        step="any"
        :aria-label="t('darkPercentile')"
        @change="emit('edited')"
    /></label>
    <label class="field"
      ><span>{{ t('darkReflectance') }}</span
      ><input
        v-model.number="state.darkReflectance"
        type="number"
        min="0"
        max="1"
        step="any"
        :aria-label="t('darkReflectance')"
        @change="emit('edited')"
    /></label>
  </template>
  <template v-else-if="state.method === 'empirical_line'">
    <section v-for="(panel, p) in state.panels" :key="p" class="calibration-panel">
      <div class="button-row">
        <strong>{{ t('calibrationPanel') }} {{ p + 1 }}</strong
        ><span class="spacer" /><button
          class="button"
          :disabled="state.panels.length <= 2"
          @click="removePanel(p)"
        >
          {{ t('remove') }}
        </button>
      </div>
      <table class="data-table">
        <thead>
          <tr>
            <th>{{ t('band') }}</th>
            <th>{{ t('panelDn') }}</th>
            <th>{{ t('panelReflectance') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(band, b) in bands" :key="band.index">
            <th scope="row">{{ band.name }}</th>
            <td>
              <input
                v-model.number="panel.dn[b]"
                type="number"
                step="any"
                :aria-label="`${t('calibrationPanel')} ${p + 1} · ${band.name} · DN`"
                @change="emit('edited')"
              />
            </td>
            <td>
              <input
                v-model.number="panel.reflectance[b]"
                type="number"
                min="0"
                max="1"
                step="any"
                :aria-label="`${t('calibrationPanel')} ${p + 1} · ${band.name} · ${t('panelReflectance')}`"
                @change="emit('edited')"
              />
            </td>
          </tr>
        </tbody>
      </table>
    </section>
    <button class="button" @click="addPanel">
      {{ t('addPanel') }}
    </button>
  </template>
  <table v-else class="data-table">
    <thead>
      <tr>
        <th>{{ t('band') }}</th>
        <th v-for="key in columns" :key="key">{{ titles[key] }}</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="(band, b) in bands" :key="band.index">
        <th scope="row">{{ band.name }}</th>
        <td v-for="key in columns" :key="key">
          <input
            v-model.number="state.coefficients[key][b]"
            type="number"
            step="any"
            :aria-label="`${band.name} · ${titles[key]}`"
            @change="emit('edited')"
          />
        </td>
      </tr>
    </tbody>
  </table>
</template>
<style scoped>
.calibration-panel {
  display: grid;
  gap: 6px;
}
.data-table {
  width: 100%;
  table-layout: fixed;
}
input {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  border: 1px solid var(--yz-border);
  background: var(--yz-panel);
  color: inherit;
  border-radius: var(--yz-radius-sm);
  padding: 4px;
}
</style>
