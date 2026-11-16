<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useWorkbench, dataValue } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { usePlotFields, featureKey } from '../app/plotFields'
import { t, format, type TextKey } from '../app/i18n'
import { formatDate } from '../app/time'
import Icon from '../app/Icon.vue'
import YSwitch from '../ui/YSwitch.vue'
import AppDialog from './AppDialog.vue'

const store = useWorkbench(),
  busy = ref(false),
  { definitions, load } = usePlotFields()

// Apply plots from another observation
const applySource = ref('')
const candidates = computed(() =>
  store.experimentObservations.filter(
    (item) => item.id !== store.observationId && (store.stats[item.id]?.plots || 0) > 0,
  ),
)
function openApply() {
  applySource.value = store.layoutSource(store.experimentId, store.observationId)?.id || ''
}
async function submitApply() {
  busy.value = true
  await store.perform(async () => {
    if (!(await store.allowLeave())) return
    await store.applyPlots(applySource.value)
    store.dialog = null
    ElMessage.success(format('plotsAdded', store.collection.features.length))
  })
  busy.value = false
}

// Export
const exportFormat = ref<'GPKG' | 'GeoJSON' | 'ESRI Shapefile'>('GPKG')
async function submitExport() {
  busy.value = true
  await store.perform(async () => {
    const path = await window.yzpt.dialogs.save(exportFormat.value)
    if (!path) return
    unwrap(
      await api().POST('/api/v1/plots:export', {
        body: { path, observation_id: store.observationId, format: exportFormat.value },
      }),
    )
    store.dialog = null
  })
  busy.value = false
}

// Plot field definitions
const fieldForm = reactive({
  key: '',
  label: '',
  type: 'text' as 'text' | 'number' | 'enum' | 'date',
  required: false,
  enumeration: '',
})
const types: { value: typeof fieldForm.type; label: TextKey }[] = [
  { value: 'text', label: 'textType' },
  { value: 'number', label: 'numberType' },
  { value: 'enum', label: 'enumType' },
  { value: 'date', label: 'dateType' },
]
const canAddField = computed(
  () =>
    /^[A-Za-z][A-Za-z0-9_]{0,39}$/.test(fieldForm.key) &&
    !!fieldForm.label.trim() &&
    (fieldForm.type !== 'enum' || !!fieldForm.enumeration.trim()),
)
async function openFields() {
  Object.assign(fieldForm, { key: '', label: '', type: 'text', required: false, enumeration: '' })
  await store.perform(() => load(true))
}
async function addField() {
  busy.value = true
  await store.perform(async () => {
    unwrap(
      await api().POST('/api/v1/plot-fields', {
        body: {
          key: fieldForm.key,
          label: fieldForm.label.trim(),
          type: fieldForm.type,
          required: fieldForm.required,
          enumeration: fieldForm.enumeration
            .split(/[,，]/)
            .map((item) => item.trim())
            .filter(Boolean),
        },
      }),
    )
    await load(true)
    Object.assign(fieldForm, { key: '', label: '', type: 'text', required: false, enumeration: '' })
  })
  busy.value = false
}

// Batch edit
const batch = reactive({ key: 'variety', value: '' as string | number })
const batchKeys = computed(() => [
  { key: 'name', label: t('name') },
  { key: 'variety', label: t('variety') },
  ...definitions.value.map((item) => ({ key: item.key, label: item.label })),
])
const batchDefinition = computed(() => definitions.value.find((item) => item.key === batch.key))
async function openBatch() {
  batch.key = 'variety'
  batch.value = ''
  await store.perform(() => load())
}
function submitBatch() {
  const keys = new Set(store.selectedIds)
  const value =
    batchDefinition.value?.type === 'number' && batch.value !== ''
      ? Number(batch.value)
      : batch.value
  const next = structuredClone(store.collection)
  next.features.forEach((feature, index) => {
    if (keys.has(featureKey(feature, index)))
      feature.properties = { ...feature.properties, [batch.key]: value }
  })
  store.edited(next)
  store.dialog = null
}

// Go to coordinate
const goto = reactive({ lon: 120.5, lat: 32.4 })
function openGoto() {
  const [lon, lat] = store.coordinate.split(',').map(Number)
  if (Number.isFinite(lon) && Number.isFinite(lat)) Object.assign(goto, { lon, lat })
}
function submitGoto() {
  store.mapAction('goto', [goto.lon, goto.lat])
  store.dialog = null
}
</script>
<template>
  <AppDialog
    name="apply"
    :title="t('applyPlots')"
    icon="copy"
    :busy="busy"
    :can-submit="!!applySource"
    :submit-label="t('apply')"
    @open="openApply"
    @submit="submitApply"
  >
    <div class="choice-list">
      <label
        v-for="item in candidates"
        :key="item.id"
        class="choice"
        :class="{ checked: applySource === item.id }"
      >
        <input v-model="applySource" type="radio" :value="item.id" :aria-label="item.name" />
        <span class="choice-main">{{ item.name }}</span>
        <span class="mono muted">{{ formatDate(dataValue(item, 'observed_at')) }}</span>
        <span class="chip"
          ><Icon name="grid_dots" :size="12" />{{ store.stats[item.id]?.plots }}</span
        >
      </label>
      <div v-if="!candidates.length" class="inline-empty">
        <Icon name="grid_dots" :size="20" />{{ t('emptyPlots') }}
      </div>
    </div>
  </AppDialog>

  <AppDialog
    name="export"
    :title="t('exportPlots')"
    icon="document_arrow_down"
    width="420px"
    :busy="busy"
    :submit-label="t('save')"
    @submit="submitExport"
  >
    <div class="choice-list">
      <label
        v-for="item in ['GPKG', 'GeoJSON', 'ESRI Shapefile'] as const"
        :key="item"
        class="choice"
        :class="{ checked: exportFormat === item }"
      >
        <input v-model="exportFormat" type="radio" :value="item" :aria-label="item" />
        <span class="choice-main">{{ item }}</span>
        <span class="mono muted">{{
          { GPKG: '.gpkg', GeoJSON: '.geojson', 'ESRI Shapefile': '.shp' }[item]
        }}</span>
      </label>
    </div>
    <div class="dialog-context">
      <Icon name="grid_dots" :size="14" />{{
        format('countPlots', store.collection.features.length)
      }}
    </div>
  </AppDialog>

  <AppDialog
    name="plotFields"
    :title="t('plotFields')"
    icon="tag"
    width="600px"
    :busy="busy"
    :can-submit="canAddField"
    :submit-label="t('add')"
    @open="openFields"
    @submit="addField"
  >
    <table v-if="definitions.length" class="edit-table">
      <thead>
        <tr>
          <th>{{ t('fieldKey') }}</th>
          <th>{{ t('fieldLabel') }}</th>
          <th>{{ t('fieldType') }}</th>
          <th>{{ t('enumeration') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in definitions" :key="item.key">
          <td class="mono">{{ item.key }}</td>
          <td>{{ item.label }}<b v-if="item.required" class="required">*</b></td>
          <td>{{ t(types.find((type) => type.value === item.type)?.label || 'textType') }}</td>
          <td class="muted">{{ item.enumeration?.join('、') }}</td>
        </tr>
      </tbody>
    </table>
    <div class="field-row">
      <label class="field">
        <span>{{ t('fieldKey') }}</span>
        <el-input v-model="fieldForm.key" :aria-label="t('fieldKey')" placeholder="treatment" />
      </label>
      <label class="field">
        <span>{{ t('fieldLabel') }}</span>
        <el-input v-model="fieldForm.label" :aria-label="t('fieldLabel')" placeholder="处理" />
      </label>
    </div>
    <div class="field-row">
      <div class="field">
        <span>{{ t('fieldType') }}</span>
        <div class="segmented">
          <button
            v-for="type in types"
            :key="type.value"
            type="button"
            :class="{ active: fieldForm.type === type.value }"
            @click="fieldForm.type = type.value"
          >
            {{ t(type.label) }}
          </button>
        </div>
      </div>
      <label class="field narrow">
        <span>{{ t('required') }}</span>
        <YSwitch v-model="fieldForm.required" :aria-label="t('required')" />
      </label>
    </div>
    <label v-if="fieldForm.type === 'enum'" class="field">
      <span>{{ t('enumeration') }}</span>
      <el-input
        v-model="fieldForm.enumeration"
        :aria-label="t('enumeration')"
        placeholder="CK, N1, N2"
      />
    </label>
  </AppDialog>

  <AppDialog
    name="batchEdit"
    :title="t('batchEdit')"
    icon="table_edit"
    width="420px"
    :submit-label="t('apply')"
    @open="openBatch"
    @submit="submitBatch"
  >
    <div class="dialog-context">
      <Icon name="grid_dots" :size="14" />{{ format('countSelected', store.selectedIds.length) }}
    </div>
    <label class="field">
      <span>{{ t('attribute') }}</span>
      <YSelect
        v-model="batch.key"
        :options="batchKeys.map((item) => ({ value: item.key, label: item.label }))"
        :aria-label="t('attribute')"
        width="100%"
      />
    </label>
    <label class="field">
      <span>{{ t('value') }}</span>
      <YSelect
        v-if="batchDefinition?.type === 'enum'"
        v-model="batch.value"
        :options="(batchDefinition.enumeration || []).map((item) => ({ value: item, label: item }))"
        :aria-label="t('value')"
        width="100%"
      />
      <el-input v-else v-model="batch.value" :aria-label="t('value')" />
    </label>
  </AppDialog>

  <AppDialog
    name="goto"
    :title="t('goto')"
    icon="location"
    width="380px"
    :submit-label="t('apply')"
    @open="openGoto"
    @submit="submitGoto"
  >
    <div class="field-row">
      <label class="field">
        <span>{{ t('longitude') }}</span>
        <el-input-number
          v-model="goto.lon"
          :min="-180"
          :max="180"
          :precision="6"
          :step="0.001"
          controls-position="right"
          :aria-label="t('longitude')"
        />
      </label>
      <label class="field">
        <span>{{ t('latitude') }}</span>
        <el-input-number
          v-model="goto.lat"
          :min="-85"
          :max="85"
          :precision="6"
          :step="0.001"
          controls-position="right"
          :aria-label="t('latitude')"
        />
      </label>
    </div>
  </AppDialog>
</template>
