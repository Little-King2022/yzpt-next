<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { computed, ref, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import { thumbnail } from '../app/thumbnails'
import CorrectionQuality from './CorrectionQuality.vue'
import { bandList, bandPresets, formatRasterResolution, sameBands } from '../map/raster'
import { api, unwrap } from '../api/client'

const store = useWorkbench()
const record = computed(() => store.activeDataset)
const raster = computed(() => record.value?.data.kind === 'raster')
const style = computed(() => record.value?.data.style)
const bands = computed(() => bandList(record.value))
const presets = computed(() => bandPresets(record.value))
const semanticClasses = computed(() => {
  const meta = record.value?.data.meta
  if (meta?.data_role !== 'semantic_class_mask') return []
  const labels = Array.isArray(meta.classes) ? meta.classes as string[] : []
  const colors = meta.class_colors as string[]
  return labels.map((label, index) => ({ label, color: colors?.[index] }))
})
const categorical = computed(() => semanticClasses.value.length > 0)
const mode = computed(() => ((style.value?.bands?.length || 1) === 1 ? 'single' : 'rgb'))
const opacity = ref(1)
let opacityTimer: ReturnType<typeof setTimeout>
watch(
  style,
  (value) => {
    opacity.value = value?.opacity ?? 1
  },
  { immediate: true },
)
const colormaps = ['viridis', 'rdylgn', 'ylgn', 'spectral', 'magma', 'greys']
function apply(change: Record<string, unknown>) {
  if (record.value) void store.perform(() => store.updateDataset(record.value!, { style: change }))
}
function setBand(position: number, value: number) {
  const next = [...(style.value?.bands || [1, 2, 3])]
  next[position] = value
  apply({ bands: next })
}
function setMode(value: 'rgb' | 'single') {
  if (value === mode.value) return
  apply(
    value === 'single'
      ? { bands: [style.value?.bands?.[0] || 1], colormap: style.value?.colormap || 'viridis' }
      : { bands: presets.value.trueColor, colormap: '' },
  )
}
function setOpacity(value: number) {
  opacity.value = value
  clearTimeout(opacityTimer)
  opacityTimer = setTimeout(() => apply({ opacity: value }), 250)
}
const stats = computed(
  () => (record.value?.data.meta?.statistics || []) as Record<string, number>[],
)
const size = computed(() => {
  const bytes = record.value?.data.size_bytes || 0
  return bytes > 1073741824
    ? `${(bytes / 1073741824).toFixed(2)} GB`
    : `${(bytes / 1048576).toFixed(1)} MB`
})
const recordedUnit = computed(() => {
  const meta = record.value?.data.meta
  const provenance = meta?.provenance as { diagnostics?: { residual_unit?: string } } | undefined
  return typeof meta?.horizontal_unit === 'string'
    ? meta.horizontal_unit
    : provenance?.diagnostics?.residual_unit
})
const queriedUnit = ref('')
watch(
  [() => record.value?.id, recordedUnit],
  async ([id, unit], _, cleanup) => {
    queriedUnit.value = ''
    const crs = record.value?.data.crs
    if (!raster.value || !id || !crs || unit || !record.value?.data.meta?.resolution?.length) return
    let active = true
    cleanup(() => {
      active = false
    })
    const info = await store.perform(async () =>
      unwrap(
        await api().GET('/api/v1/crs/resolution', {
          params: { query: { dataset_id: id, crs } },
        }),
      ),
    )
    if (active && info) queriedUnit.value = info.unit
  },
  { immediate: true },
)
const resolution = computed(() =>
  formatRasterResolution(
    record.value?.data.meta?.resolution,
    recordedUnit.value || queriedUnit.value,
  ),
)
const number = (value: number | undefined) =>
  value === undefined || value === null
    ? '—'
    : Math.abs(value) >= 100
      ? value.toFixed(0)
      : value.toFixed(3)
</script>
<template>
  <template v-if="record">
    <section class="inspector-section">
      <div v-if="thumbnail(record.id)" class="layer-thumb">
        <img :src="thumbnail(record.id)" :alt="record.name" />
      </div>
      <h3 class="wrap">{{ record.name }}</h3>
    </section>
    <template v-if="raster && style">
      <section class="inspector-section">
        <h3>{{ t('display') }}</h3>
        <div v-if="!categorical" class="preset-row">
          <button
            class="preset"
            :class="{ active: mode === 'rgb' && sameBands(style.bands, presets.trueColor) }"
            @click="apply({ bands: presets.trueColor, colormap: '' })"
          >
            <i class="swatch true-color" />{{ t('trueColor') }}
          </button>
          <button
            class="preset"
            :disabled="!presets.falseColor"
            :class="{ active: sameBands(style.bands, presets.falseColor) }"
            @click="apply({ bands: presets.falseColor, colormap: '' })"
          >
            <i class="swatch false-color" />{{ t('falseColor') }}
          </button>
          <button class="preset" :class="{ active: mode === 'single' }" @click="setMode('single')">
            <i class="swatch single" />{{ t('singleBand') }}
          </button>
        </div>
        <div class="form-stack">
          <template v-if="categorical">
            <div v-for="(item, index) in semanticClasses" :key="index" class="form-row">
              <label v-if="index === 0">
                <input
                  type="checkbox"
                  :checked="style.semantic_background_visible"
                  :aria-label="t('semanticBackgroundVisible')"
                  @change="apply({ semantic_background_visible: ($event.target as HTMLInputElement).checked })"
                />
                <i class="channel-dot" :style="{ backgroundColor: item.color }" />{{ index }} · {{ item.label }}
              </label>
              <span v-else><i class="channel-dot" :style="{ backgroundColor: item.color }" />{{ index }} · {{ item.label }}</span>
            </div>
          </template>
          <template v-else-if="mode === 'rgb'">
            <label
              v-for="(channel, position) in ['red', 'green', 'blue'] as const"
              :key="channel"
              class="form-row"
            >
              <span><i class="channel-dot" :class="channel" />{{ t(channel) }}</span>
              <YSelect
                :model-value="style.bands?.[position]"
                :options="bands.map((band) => ({ value: band.index, label: `${band.index} · ${band.name}` }))"
                :aria-label="t(channel)"
                width="100%"
                @change="(value: number) => setBand(position, value)"
              />
            </label>
          </template>
          <template v-else>
            <label class="form-row">
              <span>{{ t('band') }}</span>
              <YSelect
                :model-value="style.bands?.[0]"
                :options="bands.map((band) => ({ value: band.index, label: `${band.index} · ${band.name}` }))"
                :aria-label="t('band')"
                width="100%"
                @change="(value: number) => apply({ bands: [value] })"
              />
            </label>
            <label class="form-row">
              <span>{{ t('colormap') }}</span>
              <YSelect
                :model-value="style.colormap || 'viridis'"
                :options="colormaps.map((name) => ({ value: name, label: name, ramp: name }))"
                :aria-label="t('colormap')"
                width="100%"
                @change="(value: string) => apply({ colormap: value })"
              />
            </label>
          </template>
          <div v-if="!categorical" class="form-row">
            <span>{{ t('stretch') }}</span>
            <div class="segmented compact">
              <button
                v-for="value in ['percentile', 'std', 'minmax'] as const"
                :key="value"
                :class="{ active: (style.stretch || 'percentile') === value }"
                @click="apply({ stretch: value })"
              >
                {{ t(value) }}
              </button>
            </div>
          </div>
          <label class="form-row">
            <span>{{ t('opacity') }}</span>
            <el-slider
              :model-value="opacity"
              :min="0"
              :max="1"
              :step="0.05"
              :show-tooltip="false"
              :aria-label="t('opacity')"
              @input="(value: number | number[]) => setOpacity(Number(value))"
            />
            <small class="unit mono">{{ Math.round(opacity * 100) }}%</small>
          </label>
        </div>
      </section>
    </template>
    <section class="inspector-section">
      <h3>{{ t('metadata') }}</h3>
      <dl class="property-list">
        <dt>{{ t('format') }}</dt>
        <dd>{{ record.data.format || record.data.kind }}</dd>
        <dt>{{ t('size') }}</dt>
        <dd class="mono">{{ size }}</dd>
        <template v-if="raster">
          <dt>{{ t('dimensions') }}</dt>
          <dd class="mono">{{ record.data.meta?.width }} × {{ record.data.meta?.height }}</dd>
          <dt>{{ t('bands') }}</dt>
          <dd class="mono">{{ record.data.meta?.count }}</dd>
          <dt>{{ t('resolution') }}</dt>
          <dd class="mono">{{ resolution }}</dd>
        </template>
        <template v-else-if="record.data.kind === 'table'">
          <dt>{{ t('count') }}</dt>
          <dd class="mono">{{ record.data.meta?.row_count }}</dd>
        </template>
        <dt>{{ t('crs') }}</dt>
        <dd class="mono">{{ record.data.crs || '—' }}</dd>
      </dl>
    </section>
    <CorrectionQuality v-if="raster" :record="record" />
    <section v-if="raster && stats.length" class="inspector-section">
      <h3>{{ t('statistics') }}</h3>
      <table class="mini-table">
        <thead>
          <tr>
            <th>{{ t('band') }}</th>
            <th>{{ t('min') }}</th>
            <th>{{ t('mean') }}</th>
            <th>{{ t('max') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, index) in stats" :key="index">
            <td>{{ bands[index]?.name || index + 1 }}</td>
            <td class="mono">{{ number(item.min) }}</td>
            <td class="mono">{{ number(item.mean) }}</td>
            <td class="mono">{{ number(item.max) }}</td>
          </tr>
        </tbody>
      </table>
    </section>
  </template>
</template>
