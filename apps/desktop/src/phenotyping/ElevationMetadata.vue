<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import { useWorkbench } from '../stores/workbench'
import { usePhenotyping } from './data'
import { pt } from './zh-CN'

type Metadata = components['schemas']['ElevationMetadata']
const data = usePhenotyping(),
  workbench = useWorkbench()
const id = ref(''),
  role = ref<Metadata['data_role']>('dsm')
const unit = ref<Metadata['vertical_unit'] | ''>(''),
  datum = ref(''),
  busy = ref(false)
const records = computed(() =>
  Object.values(data.datasets)
    .flat()
    .filter((row) => row.data.meta?.count === 1 && row.data.role !== 'derived'),
)
const record = computed(() => records.value.find((row) => row.id === id.value))
const revision = ref('')
watch(id, () => {
  const row = record.value
  revision.value = row?.updated_at || ''
  role.value = row?.data.meta?.data_role === 'dtm' ? 'dtm' : 'dsm'
  unit.value = (row?.data.meta?.vertical_unit ||
    row?.data.meta?.band_unit ||
    '') as typeof unit.value
  datum.value = String(row?.data.meta?.vertical_datum || '')
})
async function save() {
  if (!record.value || !unit.value) return
  const body = {
    data_role: role.value,
    vertical_unit: unit.value,
    vertical_datum: datum.value,
    expected_revision: revision.value,
  }
  const identifier = record.value.id
  busy.value = true
  try {
    await workbench.perform(async () => {
      const saved = unwrap(
        await api().PUT('/api/v1/datasets/{identifier}/elevation', {
          params: { path: { identifier } },
          body,
        }),
      )
      if (id.value === identifier) revision.value = saved.updated_at
      await data.loadDatasets()
      ElMessage.success(pt('elevationSaved'))
    })
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <details class="ph-formula">
    <summary>{{ pt('elevationMetadata') }}</summary>
    <div class="ph-stack">
      <label class="ph-field"
        ><span>{{ pt('datasets') }}</span>
        <select v-model="id">
          <option value="">—</option>
          <option v-for="row in records" :key="row.id" :value="row.id">
            {{ data.observations.find((obs) => obs.id === row.parent_id)?.name }} · {{ row.name }}
          </option>
        </select></label
      >
      <template v-if="record">
        <label class="ph-field"
          ><span>{{ pt('elevationRole') }}</span
          ><select v-model="role">
            <option value="dsm">DSM</option>
            <option value="dtm">{{ pt('dtmGround') }}</option>
          </select></label
        >
        <label class="ph-field"
          ><span>{{ pt('verticalUnit') }}</span
          ><select v-model="unit">
            <option value="">—</option>
            <option v-for="item in ['m', 'cm', 'mm', 'ft']" :key="item">{{ item }}</option>
          </select></label
        >
        <label class="ph-field"
          ><span>{{ pt('verticalDatum') }}</span
          ><input v-model="datum" type="text" maxlength="120"
        /></label>
        <button class="button" :disabled="busy || !unit" @click="save">{{ t('save') }}</button>
      </template>
    </div>
  </details>
</template>
