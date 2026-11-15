<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import AppDialog from './AppDialog.vue'

const store = useWorkbench(),
  busy = ref(false)
const form = reactive({ name: '', code: '' })
const nextCode = computed(() => {
  const used = new Set(store.fields.map((item) => item.code))
  let number = 1
  while (used.has(`F${String(number).padStart(2, '0')}`)) number++
  return `F${String(number).padStart(2, '0')}`
})
const canSubmit = computed(() => !!form.name.trim() && (!form.code || /^F\d{2}$/.test(form.code)))
function open() {
  Object.assign(form, { name: `${t('field')} ${nextCode.value}`, code: '' })
}
async function submit() {
  busy.value = true
  await store.perform(async () => {
    const crs =
      store.collection.features.length || !store.activeDataset?.data.crs
        ? store.collection.crs
        : store.activeDataset.data.crs
    const record = unwrap(
      await api().POST('/api/v1/fields', {
        body: {
          observation_id: store.observationId,
          name: form.name.trim(),
          crs,
          ...(form.code ? { code: form.code } : {}),
        },
      }),
    )
    store.fields.push(record)
    store.fieldId = record.id
    store.dialog = null
  })
  busy.value = false
}
</script>
<template>
  <AppDialog
    name="field"
    :title="t('newField')"
    icon="frame"
    width="400px"
    :busy="busy"
    :can-submit="canSubmit"
    :submit-label="t('create')"
    @open="open"
    @submit="submit"
  >
    <div class="field-row">
      <label class="field">
        <span>{{ t('name') }}</span>
        <el-input v-model="form.name" :aria-label="t('name')" />
      </label>
      <label class="field narrow">
        <span>{{ t('fieldCode') }}</span>
        <el-input v-model="form.code" :aria-label="t('fieldCode')" :placeholder="nextCode" />
      </label>
    </div>
  </AppDialog>
</template>
