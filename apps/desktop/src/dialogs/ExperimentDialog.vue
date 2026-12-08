<script setup lang="ts">
import YCombobox from '../ui/YCombobox.vue'
import { computed, reactive, ref, useId } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import AppDialog from './AppDialog.vue'

const store = useWorkbench(),
  busy = ref(false),
  advanced = ref(false)
const crops = ['水稻', '小麦', '玉米', '大豆', '油菜']
const form = reactive({ name: '', crop: '水稻', variety_desc: '', code: '' })
const codeErrorId = useId()
const codeError = computed(() => {
  if (!form.code) return ''
  if (!/^[A-Za-z0-9_-]{1,40}$/.test(form.code)) return t('experimentCodeInvalid')
  if (store.experiments.some((item) => item.code === form.code)) return t('experimentCodeDuplicate')
  return ''
})
const canSubmit = computed(() => !!form.name.trim() && !codeError.value)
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
  if (!canSubmit.value || busy.value) return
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
        <YCombobox
          v-model="form.crop"
          allow-create
          :options="crops.map((crop) => ({ value: crop, label: crop }))"
          :aria-label="t('crop')"
          width="100%"
        />
      </label>
      <label class="field">
        <span>{{ t('code') }}</span>
        <el-input
          v-model="form.code"
          :aria-label="t('code')"
          :placeholder="nextCode"
          :aria-invalid="!!codeError"
          :aria-describedby="codeError ? codeErrorId : undefined"
          :class="{ 'invalid-code': codeError }"
        />
        <span v-if="codeError" :id="codeErrorId" class="code-error" role="status">{{
          codeError
        }}</span>
      </label>
    </div>
    <label class="field">
      <span>{{ t('varietyDesc') }}</span>
      <el-input v-model="form.variety_desc" :aria-label="t('varietyDesc')" />
    </label>
  </AppDialog>
</template>
<style scoped>
.code-error {
  color: var(--yz-danger);
  font-size: 12px;
  line-height: 1.5;
}
.invalid-code :deep(.el-input__wrapper) {
  box-shadow: 0 0 0 1px var(--yz-danger) inset;
}
</style>
