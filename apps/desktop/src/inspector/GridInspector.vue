<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'

const store = useWorkbench()
const steps: TextKey[] = ['gridStart', 'gridDirection', 'gridWidth']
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
      <el-select v-model="store.fieldId" :placeholder="t('newField')" :aria-label="t('field')">
        <el-option
          v-for="field in store.fields"
          :key="field.id"
          :label="`${field.code} ${field.name}`"
          :value="field.id"
        />
      </el-select>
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
  <section v-if="framed" class="inspector-section">
    <div class="grid-result">
      <div>
        <span>{{ t('plot') }}</span
        ><strong class="mono">{{ store.grid.count }}</strong>
      </div>
      <div>
        <span>{{ t('plotSizeResult') }}</span
        ><strong class="mono"
          >{{ store.grid.plotLength.toFixed(2) }} × {{ store.grid.plotWidth.toFixed(2) }} m</strong
        >
      </div>
    </div>
  </section>
  <section class="inspector-section actions">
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
