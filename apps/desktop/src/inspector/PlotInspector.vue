<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { usePlotFields, featureKey } from '../app/plotFields'
import { t, format, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'

const store = useWorkbench(),
  commands = useCommands(),
  { definitions, load } = usePlotFields()
onMounted(() => void store.perform(() => load()))
const selected = computed(() =>
  store.collection.features
    .map((feature, index) => ({ feature, key: featureKey(feature, index) }))
    .filter((item) => store.selectedIds.includes(item.key)),
)
const single = computed(() => (selected.value.length === 1 ? selected.value[0].feature : null))
const totalArea = computed(() =>
  selected.value.reduce((sum, item) => sum + Number(item.feature.properties?.area_m2 || 0), 0),
)
const sourceLabel: Record<string, TextKey> = {
  manual: 'manualSource',
  template: 'templateSource',
  grid: 'templateSource',
  auto: 'autoSource',
  import: 'importSource',
}
const fieldName = (id: unknown) => {
  const field = store.fields.find((item) => item.id === id)
  return field ? `${field.code} ${field.name}` : '—'
}
/** Value shared by all selected plots, or undefined when they differ. */
function common(key: string) {
  const values = new Set(selected.value.map((item) => item.feature.properties?.[key] ?? ''))
  return values.size === 1 ? ([...values][0] as string | number) : undefined
}
function update(key: string, raw: unknown) {
  const definition = definitions.value.find((item) => item.key === key)
  const value =
    definition?.type === 'number' && raw !== '' && raw !== null && raw !== undefined
      ? Number(raw)
      : (raw ?? '')
  const keys = new Set(selected.value.map((item) => item.key))
  const next = structuredClone(store.collection)
  let changed = false
  next.features.forEach((feature, index) => {
    if (keys.has(featureKey(feature, index)) && feature.properties?.[key] !== value) {
      feature.properties = { ...feature.properties, [key]: value }
      changed = true
    }
  })
  if (changed) store.edited(next)
}
</script>
<template>
  <section class="inspector-section">
    <template v-if="single">
      <div class="plot-code mono">{{ single.properties?.plot_code || '—' }}</div>
      <dl class="property-list">
        <dt>{{ t('field') }}</dt>
        <dd>{{ fieldName(single.properties?.field_id) }}</dd>
        <dt>{{ t('areaM2') }}</dt>
        <dd class="mono">
          {{
            single.properties?.area_m2 !== undefined
              ? Number(single.properties.area_m2).toFixed(2) + ' m²'
              : '—'
          }}
        </dd>
        <template v-if="single.properties?.row">
          <dt>{{ t('row') }} / {{ t('col') }}</dt>
          <dd class="mono">{{ single.properties.row }} / {{ single.properties.col }}</dd>
        </template>
        <dt>{{ t('source') }}</dt>
        <dd>{{ t(sourceLabel[String(single.properties?.source)] || 'manualSource') }}</dd>
        <template v-if="single.properties?.confidence !== undefined">
          <dt>{{ t('confidence') }}</dt>
          <dd class="mono">{{ Number(single.properties.confidence).toFixed(2) }}</dd>
        </template>
      </dl>
    </template>
    <template v-else>
      <div class="selection-summary">
        <strong>{{ format('countSelected', selected.length) }}</strong>
        <span class="mono muted">{{ totalArea.toFixed(1) }} m²</span>
      </div>
    </template>
  </section>
  <section class="inspector-section">
    <h3>{{ t('attributesGroup') }}</h3>
    <div class="form-stack">
      <label class="form-row">
        <span>{{ t('name') }}</span>
        <el-input
          :model-value="String(common('name') ?? '')"
          :placeholder="common('name') === undefined ? '…' : ''"
          :aria-label="t('name')"
          @change="(value: string) => update('name', value)"
        />
      </label>
      <label class="form-row">
        <span>{{ t('variety') }}</span>
        <el-input
          :model-value="String(common('variety') ?? '')"
          :placeholder="common('variety') === undefined ? '…' : ''"
          :aria-label="t('variety')"
          @change="(value: string) => update('variety', value)"
        />
      </label>
      <label v-for="definition in definitions" :key="definition.key" class="form-row">
        <span>{{ definition.label }}<b v-if="definition.required" class="required">*</b></span>
        <el-select
          v-if="definition.type === 'enum'"
          :model-value="common(definition.key)"
          clearable
          :aria-label="definition.label"
          @change="(value: string) => update(definition.key, value)"
          ><el-option
            v-for="item in definition.enumeration"
            :key="item"
            :label="item"
            :value="item"
        /></el-select>
        <el-date-picker
          v-else-if="definition.type === 'date'"
          :model-value="String(common(definition.key) ?? '') || undefined"
          type="date"
          value-format="YYYY-MM-DD"
          :aria-label="definition.label"
          @change="(value: string) => update(definition.key, value)"
        />
        <el-input
          v-else
          :model-value="String(common(definition.key) ?? '')"
          :placeholder="common(definition.key) === undefined ? '…' : ''"
          :aria-label="definition.label"
          @change="(value: string) => update(definition.key, value)"
        />
      </label>
    </div>
  </section>
  <section class="inspector-section actions">
    <button class="button block" @click="commands.execute('view.attributes')">
      <Icon name="table" :size="16" />{{ t('attributes') }}
    </button>
    <button class="button block" @click="commands.execute('plot.fields')">
      <Icon name="tag" :size="16" />{{ t('plotFields') }}
    </button>
    <button class="button block danger-text" @click="commands.execute('plot.remove')">
      <Icon name="delete" :size="16" />{{ t('remove') }}
    </button>
  </section>
</template>
