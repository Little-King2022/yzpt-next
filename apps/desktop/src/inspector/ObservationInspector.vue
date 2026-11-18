<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useWorkbench, dataValue, type RecordView } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { isoDay } from '../app/time'
import { useMetadataDraft } from '../app/metadataDraft'

const store = useWorkbench(),
  commands = useCommands()
const defaults = {
  name: '',
  observed_at: '',
  growth_stage: '',
  sensor_profile_id: '',
  location: '',
  remark: '',
  height_m: undefined as number | undefined,
  overlap_percent: undefined as number | undefined,
  speed_mps: undefined as number | undefined,
}
const form = reactive({ ...defaults })
const saving = ref(false)
const stats = computed(() => store.stats[store.observationId])
function read(record: RecordView) {
  const flight = (record.data.flight || {}) as Record<string, number | undefined>
  return {
    name: record.name,
    observed_at: isoDay(dataValue(record, 'observed_at')),
    growth_stage: String(dataValue(record, 'growth_stage') || ''),
    sensor_profile_id: String(dataValue(record, 'sensor_profile_id') || ''),
    location: String(dataValue(record, 'location') || ''),
    remark: String(dataValue(record, 'remark') || ''),
    height_m: flight.height_m,
    overlap_percent: flight.overlap_percent,
    speed_mps: flight.speed_mps,
  }
}
const draft = useMetadataDraft('observation', () => store.activeObservation,
  () => ({ ...form }), (value) => Object.assign(form, defaults, value), read)
const { dirty, conflict } = draft
async function save() {
  const record = store.activeObservation
  if (!record || conflict.value) return
  const [key, submitted] = draft.capture()
  saving.value = true
  await store.perform(async () => {
    const flight: Record<string, number> = {}
    for (const key of ['height_m', 'overlap_percent', 'speed_mps'] as const)
      if (typeof form[key] === 'number') flight[key] = form[key] as number
    const updated = unwrap(
      await api().PUT('/api/v1/observations/{identifier}', {
        params: { path: { identifier: record.id } },
        headers: { 'If-Match': draft.revision.value },
        body: {
          experiment_id: record.parent_id || store.experimentId,
          code: record.code,
          name: form.name.trim() || record.name,
          observed_at: new Date(`${form.observed_at}T00:00:00`).toISOString(),
          growth_stage: form.growth_stage.trim() || null,
          sensor_profile_id: form.sensor_profile_id,
          location: form.location,
          remark: form.remark,
          flight,
          params_override: (record.data.params_override as Record<string, unknown>) || {},
        },
      }),
    )
    draft.saved(key, submitted, updated)
    await store.refreshHierarchy()
    ElMessage.success(`${t('saved')}「${updated.name}」`)
  })
  saving.value = false
}
</script>
<template>
  <section class="inspector-section">
    <div class="stat-tiles">
      <div class="stat-tile plot-crop-count">
        <Icon name="image" :size="16" /><strong>{{ stats?.plot_crops || 0 }}</strong
        ><span>{{ t('plotCrop') }}</span>
      </div>
      <button class="stat-tile" @click="store.inspectorFocus = 'plotLayer'">
        <Icon name="grid_dots" :size="16" /><strong>{{ store.collection.features.length }}</strong
        ><span>{{ t('plot') }}</span>
      </button>
      <div class="stat-tile">
        <Icon name="image" :size="16" /><strong>{{ stats?.rasters || 0 }}</strong
        ><span>{{ t('imagery') }}</span>
      </div>
      <div class="stat-tile">
        <Icon name="frame" :size="16" /><strong>{{ store.fields.length }}</strong
        ><span>{{ t('field') }}</span>
      </div>
    </div>
  </section>
  <section class="inspector-section">
    <h3>
      {{ t('observation') }} <span class="mono muted">{{ store.activeObservation?.code }}</span>
    </h3>
    <div class="form-stack">
      <label class="form-row"
        ><span>{{ t('name') }}</span
        ><el-input v-model="form.name" :aria-label="t('name')"
      /></label>
      <label class="form-row"
        ><span>{{ t('observedAt') }}</span
        ><el-date-picker
          v-model="form.observed_at"
          type="date"
          value-format="YYYY-MM-DD"
          :clearable="false"
          :aria-label="t('observedAt')"
      /></label>
      <label class="form-row"
        ><span>{{ t('growthStage') }}</span
        ><el-input v-model="form.growth_stage" :aria-label="t('growthStage')" maxlength="80"
      /></label>
      <label class="form-row"
        ><span>{{ t('sensor') }}</span
        ><YSelect
          v-model="form.sensor_profile_id"
          :options="store.sensors.map((item) => ({ value: item.id, label: item.name }))"
          :aria-label="t('sensor')"
          width="100%"
      /></label>
      <label class="form-row"
        ><span>{{ t('location') }}</span
        ><el-input v-model="form.location" :aria-label="t('location')"
      /></label>
    </div>
  </section>
  <section class="inspector-section">
    <h3>{{ t('flight') }}</h3>
    <div class="form-stack">
      <label class="form-row"
        ><span>{{ t('flightHeight') }}</span
        ><el-input-number
          v-model="form.height_m"
          :min="0"
          :value-on-clear="null"
          controls-position="right"
          :aria-label="t('flightHeight')"
        /><small class="unit">m</small></label
      >
      <label class="form-row"
        ><span>{{ t('overlap') }}</span
        ><el-input-number
          v-model="form.overlap_percent"
          :min="0"
          :max="100"
          :value-on-clear="null"
          controls-position="right"
          :aria-label="t('overlap')"
        /><small class="unit">%</small></label
      >
      <label class="form-row"
        ><span>{{ t('flightSpeed') }}</span
        ><el-input-number
          v-model="form.speed_mps"
          :min="0"
          :step="0.5"
          :value-on-clear="null"
          controls-position="right"
          :aria-label="t('flightSpeed')"
        /><small class="unit">m/s</small></label
      >
      <label class="form-row"
        ><span>{{ t('remark') }}</span
        ><el-input
          v-model="form.remark"
          type="textarea"
          :autosize="{ minRows: 2, maxRows: 4 }"
          :aria-label="t('remark')"
      /></label>
    </div>
    <div v-if="dirty" class="button-row end">
      <span v-if="conflict" role="status">{{ t('metadataConflict') }}</span>
      <button class="button" :disabled="saving" @click="draft.reset()">{{ t('reset') }}</button>
      <button class="button primary" :disabled="saving || conflict" @click="save">{{ t('save') }}</button>
    </div>
  </section>
  <section class="inspector-section">
    <h3>
      {{ t('field') }}
      <button
        class="icon-button"
        :title="t('newField')"
        :aria-label="t('newField')"
        @click="store.dialog = 'field'"
      >
        <Icon name="add" :size="14" />
      </button>
    </h3>
    <div class="chip-list">
      <button
        v-for="field in store.fields"
        :key="field.id"
        class="chip selectable"
        :class="{ active: field.id === store.fieldId }"
        @click="store.fieldId = field.id"
      >
        <span class="mono">{{ field.code }}</span
        >{{ field.name }}
      </button>
      <span v-if="!store.fields.length" class="muted">—</span>
    </div>
  </section>
  <section class="inspector-section actions">
    <button class="button block" @click="commands.execute('view.attributes')">
      <Icon name="table" :size="16" />{{ t('attributes') }}
    </button>
    <button class="button block danger-text" @click="commands.execute('observation.delete')">
      <Icon name="delete" :size="16" />{{ t('deleteObservation') }}
    </button>
  </section>
</template>
