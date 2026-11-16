<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { computed } from 'vue'
import { useWorkbench, type GridSettings } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'

const store = useWorkbench()
const steps = computed<TextKey[]>(() => [
  'gridStart',
  'gridDirection',
  store.grid.settings.shape === 'parallelogram' ? 'gridOppositeCorner' : 'gridWidth',
])
type NumericSetting = {
  [K in keyof GridSettings]: GridSettings[K] extends number ? K : never
}[keyof GridSettings]
interface Parameter {
  key: NumericSetting
  label: TextKey
  unit: string
  min?: number
  max?: number
  step: number
}
const margins: Parameter[] = [
  { key: 'boundaryInset', label: 'gridBoundaryInset', unit: 'm', step: 0.1 },
  { key: 'plotInset', label: 'gridPlotInset', unit: 'm', step: 0.1 },
]
const centerTransforms: Parameter[] = [
  { key: 'rotation', label: 'gridRotation', unit: '°', min: -360, max: 360, step: 1 },
  { key: 'scaleX', label: 'gridScaleX', unit: '%', min: 0.01, step: 1 },
  { key: 'scaleY', label: 'gridScaleY', unit: '%', min: 0.01, step: 1 },
  { key: 'skewX', label: 'gridSkewX', unit: '°', min: -88, max: 88, step: 1 },
  { key: 'skewY', label: 'gridSkewY', unit: '°', min: -88, max: 88, step: 1 },
]
const parameterGroups: { title: TextKey; parameters: Parameter[] }[] = [
  { title: 'gridPlotTransform', parameters: centerTransforms },
  {
    title: 'gridTranslation',
    parameters: [
      { key: 'offsetX', label: 'gridOffsetX', unit: 'm', step: 0.1 },
      { key: 'offsetY', label: 'gridOffsetY', unit: 'm', step: 0.1 },
    ],
  },
]
function resetTransform() {
  Object.assign(store.grid.settings, {
    boundaryInset: 0,
    plotInset: 0,
    rotation: 0,
    offsetX: 0,
    offsetY: 0,
    scaleX: 100,
    scaleY: 100,
    skewX: 0,
    skewY: 0,
  })
}
const framed = computed(() => !!store.grid.corners)
function cancel() {
  store.stopTools()
  store.mapAction('select')
}
function generate() {
  store.mapAction('gridGenerate')
  void store.perform(() => store.savePreferences({ grid: { ...store.grid.settings } }))
}
</script>
<template>
  <section class="inspector-section">
    <label class="form-row">
      <span>{{ t('gridShape') }}</span>
      <YSelect
        v-model="store.grid.settings.shape"
        :aria-label="t('gridShape')"
        width="100%"
        :options="[
          { value: 'rectangle', label: t('rectangle') },
          { value: 'parallelogram', label: t('gridParallelogram') },
        ]"
      />
    </label>
    <ol class="steps">
      <li
        v-for="(step, index) in steps"
        :key="step"
        :class="{
          done: framed || store.grid.clicks > index,
          current: !framed && store.grid.clicks === index,
        }"
      >
        <i>{{ index + 1 }}</i
        ><span>{{ t(step) }}</span>
      </li>
    </ol>
  </section>
  <section class="inspector-section">
    <div class="form-grid">
      <label
        ><span>{{ t('rows') }}</span
        ><el-input-number
          v-model="store.grid.settings.rows"
          :min="1"
          :max="100"
          controls-position="right"
          :aria-label="t('rows')"
      /></label>
      <label
        ><span>{{ t('columns') }}</span
        ><el-input-number
          v-model="store.grid.settings.columns"
          :min="1"
          :max="100"
          controls-position="right"
          :aria-label="t('columns')"
      /></label>
      <label
        ><span>{{ t('rowGap') }} <small class="unit">m</small></span
        ><el-input-number
          v-model="store.grid.settings.rowGap"
          :min="0"
          :step="0.1"
          :precision="2"
          controls-position="right"
          :aria-label="t('rowGap')"
      /></label>
      <label
        ><span>{{ t('columnGap') }} <small class="unit">m</small></span
        ><el-input-number
          v-model="store.grid.settings.columnGap"
          :min="0"
          :step="0.1"
          :precision="2"
          controls-position="right"
          :aria-label="t('columnGap')"
      /></label>
    </div>
    <div class="form-grid">
      <label v-for="parameter in margins" :key="parameter.key">
        <span
          >{{ t(parameter.label) }} <small class="unit">{{ parameter.unit }}</small></span
        >
        <el-input-number
          v-model="store.grid.settings[parameter.key]"
          :step="parameter.step"
          :precision="2"
          controls-position="right"
          :aria-label="t(parameter.label)"
        />
      </label>
    </div>
    <div class="form-row">
      <span>{{ t('numbering') }}</span>
      <div class="segmented compact">
        <button
          :class="{ active: store.grid.settings.order === 'row' }"
          @click="store.grid.settings.order = 'row'"
        >
          {{ t('rowOrder') }}
        </button>
        <button
          :class="{ active: store.grid.settings.order === 'serpentine' }"
          @click="store.grid.settings.order = 'serpentine'"
        >
          {{ t('serpentine') }}
        </button>
      </div>
    </div>
    <label class="form-row">
      <span>{{ t('field') }}</span>
      <YSelect
        v-model="store.fieldId"
        :options="
          store.fields.map((field) => ({ value: field.id, label: `${field.code} ${field.name}` }))
        "
        :placeholder="t('newField')"
        :aria-label="t('field')"
        width="100%"
      />
      <button
        class="icon-button"
        :title="t('newField')"
        :aria-label="t('newField')"
        @click="store.dialog = 'field'"
      >
        <Icon name="add" :size="14" />
      </button>
    </label>
  </section>
  <section v-for="group in parameterGroups" :key="group.title" class="inspector-section">
    <h3>{{ t(group.title) }}</h3>
    <div class="form-grid">
      <label
        v-for="parameter in group.parameters"
        :key="parameter.key"
        :class="{ 'grid-wide': parameter.key === 'rotation' }"
      >
        <span
          >{{ t(parameter.label) }} <small class="unit">{{ parameter.unit }}</small></span
        >
        <el-input-number
          v-model="store.grid.settings[parameter.key]"
          :min="parameter.min"
          :max="parameter.max"
          :step="parameter.step"
          :precision="2"
          controls-position="right"
          :aria-label="t(parameter.label)"
        />
      </label>
    </div>
    <button v-if="group.title === 'gridTranslation'" class="button block" @click="resetTransform">
      {{ t('gridResetTransform') }}
    </button>
  </section>
  <section v-if="framed" class="inspector-section">
    <div class="grid-result">
      <div>
        <span>{{ t('plot') }}</span
        ><strong class="mono">{{ store.grid.count }}</strong>
      </div>
      <div>
        <span>{{ t('gridEdgeLengths') }}</span
        ><strong class="mono"
          >{{ store.grid.plotLength.toFixed(2) }} × {{ store.grid.plotWidth.toFixed(2) }} m</strong
        >
      </div>
    </div>
  </section>
  <section class="inspector-section actions grid-actions">
    <p v-if="store.grid.error" class="grid-error" role="alert">{{ t(store.grid.error) }}</p>
    <button class="button primary block" :disabled="!framed || !store.grid.count" @click="generate">
      <Icon name="checkmark" :size="16" />{{ t('generate') }}
    </button>
    <button v-if="framed" class="button block" @click="store.mapAction('grid')">
      <Icon name="arrow_reset" :size="16" />{{ t('redraw') }}
    </button>
    <button class="button block" @click="cancel">
      {{ t('cancel') }}
    </button>
  </section>
</template>
<style scoped>
.grid-wide {
  grid-column: 1 / -1;
}
.grid-actions {
  position: sticky;
  bottom: 0;
  background: var(--yz-panel);
  z-index: 1;
}
.grid-error {
  color: var(--yz-danger);
  font-size: 12px;
  margin: 0 0 6px;
}
</style>
