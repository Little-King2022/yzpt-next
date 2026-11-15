<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useWorkbench, dataValue } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t, format } from '../app/i18n'
import { isoDay } from '../app/time'
import Icon from '../app/Icon.vue'
import AppDialog from './AppDialog.vue'
import SensorDialog from './SensorDialog.vue'

const store = useWorkbench(),
  busy = ref(false),
  nameEdited = ref(false),
  sensorOpen = ref(false)
const form = reactive({
  day: isoDay(new Date()),
  sensor_profile_id: '',
  name: '',
  location: '',
  files: [] as string[],
  inherit: true,
})
const source = computed(() => store.layoutSource())
const sensorName = computed(
  () => store.sensors.find((item) => item.id === form.sensor_profile_id)?.name || '',
)
const suggestedName = computed(() =>
  format('nthObservation', store.experimentObservations.length + 1).concat(
    sensorName.value ? ` · ${sensorName.value}` : '',
  ),
)
watch(suggestedName, (value) => {
  if (!nameEdited.value) form.name = value
})
const canSubmit = computed(() => !!form.name.trim() && !!form.sensor_profile_id && !!form.day)
const basename = (path: string) => path.split(/[\\/]/).filter(Boolean).at(-1) || path
function open() {
  const previous = store.experimentObservations.at(-1)
  nameEdited.value = false
  Object.assign(form, {
    day: isoDay(new Date()),
    sensor_profile_id:
      String(dataValue(previous, 'sensor_profile_id') || '') || store.sensors[0]?.id || '',
    location: String(dataValue(previous, 'location') || ''),
    files: [],
    inherit: true,
  })
  form.name = suggestedName.value
}
async function chooseFiles() {
  const paths = await window.yzpt.dialogs.open('raster', true)
  form.files = [...new Set([...form.files, ...paths])]
}
async function submit() {
  busy.value = true
  await store.perform(async () => {
    if (!(await store.allowLeave())) return
    const record = unwrap(
      await api().POST('/api/v1/observations', {
        body: {
          experiment_id: store.experimentId,
          name: form.name.trim(),
          observed_at: new Date(`${form.day}T00:00:00`).toISOString(),
          sensor_profile_id: form.sensor_profile_id,
          location: form.location,
          remark: '',
          flight: {},
          params_override: {},
        },
      }),
    )
    store.dialog = null
    if (form.inherit && source.value) await store.applyPlots(source.value.id, record.id)
    await store.refresh()
    await store.openObservation(record.id)
    if (form.files.length) {
      await store.importPaths(form.files, 'raster', record.id)
      ElMessage.success(`${t('importQueued')} · ${form.files.length}`)
    }
  })
  busy.value = false
}
</script>
<template>
  <AppDialog
    name="observation"
    :title="t('newObservation')"
    icon="camera_add"
    width="540px"
    :busy="busy"
    :can-submit="canSubmit"
    :submit-label="t('create')"
    @open="open"
    @submit="submit"
  >
    <div class="dialog-context">
      <Icon name="beaker" :size="14" />{{ store.activeExperiment?.name }}
      <span class="mono muted">{{ store.activeExperiment?.code }}</span>
    </div>
    <div class="field-row">
      <label class="field">
        <span>{{ t('observedAt') }}</span>
        <el-date-picker
          v-model="form.day"
          type="date"
          value-format="YYYY-MM-DD"
          :clearable="false"
          :aria-label="t('observedAt')"
        />
      </label>
      <label class="field">
        <span>{{ t('sensor') }}</span>
        <div class="inline-control">
          <el-select v-model="form.sensor_profile_id" :aria-label="t('sensor')"
            ><el-option
              v-for="item in store.sensors"
              :key="item.id"
              :label="item.name"
              :value="item.id"
          /></el-select>
          <button
            class="icon-button bordered"
            type="button"
            :title="`${t('add')}${t('sensor')}`"
            :aria-label="`${t('add')}${t('sensor')}`"
            @click="sensorOpen = true"
          >
            <Icon name="add" :size="14" />
          </button>
        </div>
      </label>
    </div>
    <label class="field">
      <span>{{ t('name') }}</span>
      <el-input v-model="form.name" :aria-label="t('name')" @input="nameEdited = true" />
    </label>
    <div class="field">
      <span>{{ t('imagery') }}</span>
      <div class="file-list">
        <div v-for="path in form.files" :key="path" class="file-item">
          <Icon name="image" :size="16" />
          <span class="file-name" :title="path">{{ basename(path) }}</span>
          <button
            class="icon-button"
            type="button"
            :aria-label="t('remove')"
            @click="form.files = form.files.filter((item) => item !== path)"
          >
            <Icon name="dismiss" :size="12" />
          </button>
        </div>
        <button class="file-add" type="button" @click="chooseFiles">
          <Icon name="image_add" :size="16" />{{ t('addImagery') }}
          <span class="muted">.tif · .img</span>
        </button>
      </div>
    </div>
    <label v-if="source" class="check-card" :class="{ checked: form.inherit }">
      <el-checkbox v-model="form.inherit" :aria-label="t('inheritPlots')" />
      <Icon name="grid_dots" :size="18" />
      <span class="check-text">
        <strong>{{ t('inheritPlots') }}</strong>
        <small
          >{{ source.name }} · {{ format('countPlots', store.stats[source.id]?.plots || 0) }}</small
        >
      </span>
    </label>
    <SensorDialog v-model="sensorOpen" @created="(id: string) => (form.sensor_profile_id = id)" />
  </AppDialog>
</template>
