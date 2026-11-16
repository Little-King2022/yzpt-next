<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { computed, onMounted } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { usePlotFields } from '../app/plotFields'
import { t, type TextKey } from '../app/i18n'
import { legend } from '../map/style'

const store = useWorkbench(),
  { definitions, load } = usePlotFields()
onMounted(() => void store.perform(() => load()))
const builtIn: { key: string; label: TextKey }[] = [
  { key: 'name', label: 'name' },
  { key: 'plot_code', label: 'plotCode' },
  { key: 'variety', label: 'variety' },
  { key: 'row', label: 'row' },
  { key: 'col', label: 'col' },
  { key: 'area_m2', label: 'areaM2' },
  { key: 'source', label: 'source' },
  { key: 'confidence', label: 'confidence' },
]
const attributes = computed(() => [
  ...builtIn.map((item) => ({ key: item.key, label: t(item.label) })),
  ...definitions.value.map((item) => ({ key: item.key, label: item.label })),
])
const entries = computed(() =>
  legend(
    store.vectorStyle,
    store.collection.features.map((feature) => feature.properties?.[store.vectorStyle.field]),
  ),
)
const swatches = ['#f2b705', '#ffffff', '#2bb3c0', '#e8613c', '#5fbf4f', '#e4569b']
</script>
<template>
  <section class="inspector-section">
    <h3>{{ t('plot') }}</h3>
    <div class="form-stack">
      <div class="form-row">
        <span>{{ t('mode') }}</span>
        <div class="segmented compact">
          <button
            v-for="mode in ['single', 'categorized', 'graduated'] as const"
            :key="mode"
            :class="{ active: store.vectorStyle.mode === mode }"
            @click="store.vectorStyle.mode = mode"
          >
            {{ t(mode) }}
          </button>
        </div>
      </div>
      <label v-if="store.vectorStyle.mode !== 'single'" class="form-row">
        <span>{{ t('attribute') }}</span>
        <YSelect
          v-model="store.vectorStyle.field"
          :options="attributes.map((item) => ({ value: item.key, label: item.label }))"
          :aria-label="t('attribute')"
          width="100%"
        />
      </label>
      <div v-else class="form-row">
        <span>{{ t('color') }}</span>
        <div class="swatch-row">
          <button
            v-for="color in swatches"
            :key="color"
            class="color-swatch"
            :class="{ active: store.vectorStyle.color === color }"
            :style="{ background: color }"
            :aria-label="color"
            @click="store.vectorStyle.color = color"
          />
          <el-color-picker
            v-model="store.vectorStyle.color"
            size="small"
            :aria-label="t('color')"
          />
        </div>
      </div>
      <label class="form-row">
        <span>{{ t('label') }}</span>
        <YSelect
          v-model="store.vectorStyle.label"
          :options="[
            { value: '', label: t('none') },
            ...attributes.map((item) => ({ value: item.key, label: item.label })),
          ]"
          :aria-label="t('label')"
          width="100%"
        />
      </label>
    </div>
  </section>
  <section v-if="entries.length" class="inspector-section">
    <h3>{{ t('legend') }}</h3>
    <ul class="legend">
      <li v-for="entry in entries" :key="entry.label">
        <i :style="{ background: entry.color }" /><span>{{ entry.label }}</span>
      </li>
    </ul>
  </section>
</template>
