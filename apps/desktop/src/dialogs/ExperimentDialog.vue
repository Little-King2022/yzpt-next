<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import AppDialog from './AppDialog.vue'

const store = useWorkbench(),
  busy = ref(false),
  advanced = ref(false)
const crops = ['水稻', '小麦', '玉米', '大豆', '油菜']
const form = reactive({ name: '', crop: '水稻', variety_desc: '', code: '' })
const canSubmit = computed(
  () => !!form.name.trim() && (!form.code || /^[A-Za-z0-9_-]{1,40}$/.test(form.code)),
)
const nextCode = computed(() => {
  const used = new Set(store.experiments.map((item) => item.code))
  let number = 1
  while (used.has(`T${String(number).padStart(2, '0')}`)) number++
  return `T${String(number).padStart(2, '0')}`
})
function open() {
  const previous = store.experiments.at(-1)
  Object.assign(form, {
    name: '',
    crop: String(previous?.data.crop || '水稻'),
    variety_desc: '',
    code: '',
  })
  advanced.value = false
}
async function submit() {
  busy.value = true
  await store.perform(async () => {
    if (!(await store.allowLeave())) return
    const record = unwrap(
      await api().POST('/api/v1/experiments', {
        body: {
          name: form.name.trim(),
          crop: form.crop,
          variety_desc: form.variety_desc,
          field_count: 1,
          ...(form.code ? { code: form.code } : {}),
        },
      }),
    )
    store.dialog = null
    await store.refresh()
    await store.selectExperiment(record.id)
  })
  busy.value = false
}
</script>
<template>
  <AppDialog
    name="experiment"
    :title="t('newExperiment')"
    icon="beaker"
    :busy="busy"
    :can-submit="canSubmit"
    :submit-label="t('create')"
    @open="open"
    @submit="submit"
  >
    <label class="field">
      <span>{{ t('name') }}</span>
      <el-input v-model="form.name" :aria-label="t('name')" placeholder="2026 早稻品比试验" />
    </label>
    <div class="field-row">
      <label class="field">
        <span>{{ t('crop') }}</span>
        <el-select
          v-model="form.crop"
          filterable
          allow-create
          default-first-option
          :aria-label="t('crop')"
          ><el-option v-for="crop in crops" :key="crop" :label="crop" :value="crop"
        /></el-select>
      </label>
      <label class="field">
        <span>{{ t('code') }}</span>
        <el-input v-model="form.code" :aria-label="t('code')" :placeholder="nextCode" />
      </label>
    </div>
    <label class="field">
      <span>{{ t('varietyDesc') }}</span>
      <el-input v-model="form.variety_desc" :aria-label="t('varietyDesc')" />
    </label>
  </AppDialog>
</template>
