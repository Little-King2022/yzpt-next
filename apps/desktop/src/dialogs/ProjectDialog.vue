<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useWorkbench, dataValue } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { t } from '../app/i18n'
import AppDialog from './AppDialog.vue'

const store = useWorkbench()
const mode = ref<'project' | 'projectProperties'>('project'),
  busy = ref(false)
const districts = ref<components['schemas']['District'][]>([])
const form = reactive({ path: '', name: '', region_code: '', owner: '', description: '' })
const canSubmit = computed(() =>
  mode.value === 'project'
    ? !!form.path && !!form.name.trim() && /^\d{6}$/.test(form.region_code)
    : !!form.name.trim(),
)
const districtName = computed(
  () => districts.value.find((item) => item.code === form.region_code)?.name || '',
)
async function open(name: string) {
  mode.value = name as typeof mode.value
  const project = store.workspace.project
  Object.assign(form, {
    path: '',
    name: name === 'projectProperties' ? project?.name || '' : '',
    region_code: name === 'projectProperties' ? dataValue(project, 'region_code') || '' : '',
    owner: name === 'projectProperties' ? dataValue(project, 'owner') || '' : '',
    description: name === 'projectProperties' ? dataValue(project, 'description') || '' : '',
  })
  if (!districts.value.length)
    await store.perform(async () => {
      districts.value = unwrap(await api().GET('/api/v1/districts'))
    })
}
async function choose() {
  const paths = await window.yzpt.dialogs.open('directory')
  if (!paths[0]) return
  form.path = paths[0]
  if (!form.name) form.name = paths[0].split(/[\\/]/).filter(Boolean).at(-1) || ''
}
function suggestions(query: string, callback: (items: { value: string; label: string }[]) => void) {
  const text = query.trim()
  callback(
    districts.value
      .filter((item) => !text || item.code.startsWith(text) || item.name.includes(text))
      .slice(0, 50)
      .map((item) => ({ value: item.code, label: `${item.code}  ${item.name}` })),
  )
}
async function submit() {
  busy.value = true
  await store.perform(async () => {
    if (mode.value === 'project') {
      await store.newWorkspace({
        path: form.path,
        name: form.name.trim(),
        region_code: form.region_code,
        default_params: {},
      })
    } else {
      const project = store.workspace.project!
      unwrap(
        await api().PUT('/api/v1/project', {
          body: {
            name: form.name.trim(),
            owner: form.owner,
            description: form.description,
            default_params: (project.data.default_params as Record<string, unknown>) || {},
          },
        }),
      )
      store.workspace = unwrap(await api().GET('/api/v1/workspace'))
      ElMessage.success(`${t('saved')}「${form.name}」`)
    }
    store.dialog = null
  })
  busy.value = false
}
</script>
<template>
  <AppDialog
    :name="['project', 'projectProperties']"
    :title="mode === 'project' ? t('newProject') : t('projectProperties')"
    :icon="mode === 'project' ? 'folder_add' : 'settings'"
    :busy="busy"
    :can-submit="canSubmit"
    :submit-label="mode === 'project' ? t('create') : t('save')"
    @open="open"
    @submit="submit"
  >
    <label v-if="mode === 'project'" class="field">
      <span>{{ t('folder') }}</span>
      <div class="path-picker">
        <el-input :model-value="form.path" readonly :aria-label="t('folder')" @click="choose" />
        <button class="button" type="button" @click="choose">{{ t('choose') }}</button>
      </div>
    </label>
    <label class="field">
      <span>{{ t('name') }}</span>
      <el-input v-model="form.name" :aria-label="t('name')" />
    </label>
    <label v-if="mode === 'project'" class="field">
      <span>{{ t('regionCode') }}</span>
      <el-autocomplete
        v-model="form.region_code"
        :fetch-suggestions="suggestions"
        :aria-label="t('regionCode')"
        placeholder="320682"
        :trigger-on-focus="true"
        ><template #default="{ item }">{{ item.label }}</template
        ><template #suffix
          ><span class="input-suffix">{{ districtName }}</span></template
        ></el-autocomplete
      >
    </label>
    <template v-else>
      <label class="field">
        <span>{{ t('regionCode') }}</span>
        <el-input :model-value="`${form.region_code}  ${districtName}`" disabled />
      </label>
      <label class="field">
        <span>{{ t('owner') }}</span>
        <el-input v-model="form.owner" :aria-label="t('owner')" />
      </label>
      <label class="field">
        <span>{{ t('description') }}</span>
        <el-input
          v-model="form.description"
          type="textarea"
          :autosize="{ minRows: 2, maxRows: 5 }"
          :aria-label="t('description')"
        />
      </label>
    </template>
  </AppDialog>
</template>
