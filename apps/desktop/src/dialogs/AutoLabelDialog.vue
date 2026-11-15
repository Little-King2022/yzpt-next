<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useWorkbench, type ModelAddin } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AppDialog from './AppDialog.vue'

const store = useWorkbench(),
  busy = ref(false),
  installing = ref(false)
const licenses: ModelAddin['license'][] = [
  'LicenseRef-Private-Evaluation',
  'AGPL-3.0-only',
  'MIT',
  'Apache-2.0',
  'BSD-3-Clause',
]
const form = reactive({
  model: '',
  mode: 'overview' as 'overview' | 'tiled',
  confidence: 0.45,
  iou: 0.25,
  tile_size: 4096,
  device: 'cuda:0' as 'cuda:0' | 'cpu',
})
const model = computed(() => store.models.find((item) => item.id === form.model))
const canSubmit = computed(() => !!model.value?.available && !!store.datasetId)
const licenseLabel = (value: string) =>
  value === 'LicenseRef-Private-Evaluation' ? t('privateEvaluation') : value
function useDefaults(id: string) {
  const entry = store.models.find((item) => item.id === id)
  if (entry) Object.assign(form, { confidence: entry.confidence, iou: entry.iou })
}
async function open() {
  await store.perform(store.loadModels)
  const saved = (store.preferences.autolabel || {}) as Partial<typeof form>
  const available = store.models.filter((item) => item.available)
  const remembered = available.some((item) => item.id === saved.model)
  Object.assign(form, {
    model: remembered ? saved.model : available[0]?.id || '',
    mode: saved.mode || 'overview',
    tile_size: saved.tile_size ?? 4096,
    device: store.gpuAvailable ? saved.device || 'cuda:0' : 'cpu',
  })
  if (remembered)
    Object.assign(form, { confidence: saved.confidence ?? 0.45, iou: saved.iou ?? 0.25 })
  else useDefaults(form.model)
}
async function installModel() {
  const paths = await window.yzpt.dialogs.open('model')
  if (!paths[0]) return
  installing.value = true
  await store.perform(async () => {
    const installed = unwrap(
      await api().POST('/api/v1/models:install', { body: { path: paths[0] } }),
    )
    await store.loadModels()
    form.model = installed.id
    useDefaults(installed.id)
  })
  installing.value = false
}
async function setLicense(value: ModelAddin['license']) {
  const entry = model.value
  if (!entry) return
  await store.perform(async () => {
    unwrap(
      await api().PATCH('/api/v1/models/{identifier}', {
        params: { path: { identifier: entry.id } },
        body: { license: value },
      }),
    )
    await store.loadModels()
  })
}
async function removeModel() {
  const entry = model.value
  if (!entry) return
  try {
    await ElMessageBox.confirm(entry.name, `${t('remove')}「${entry.name}」`, {
      type: 'warning',
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
      confirmButtonClass: 'el-button--danger',
    })
  } catch {
    return
  }
  await store.perform(async () => {
    unwrap(
      await api().DELETE('/api/v1/models/{identifier}', {
        params: { path: { identifier: entry.id } },
      }),
    )
    await store.loadModels()
    form.model = store.models.find((item) => item.available)?.id || ''
    useDefaults(form.model)
  })
}
async function submit() {
  const entry = model.value
  if (!entry) return
  busy.value = true
  await store.perform(async () => {
    unwrap(
      await api().POST('/api/v1/plots:auto-label', {
        body: {
          dataset_id: store.datasetId,
          model_id: entry.id,
          mode: form.mode,
          confidence: form.confidence,
          iou: form.iou,
          tile_size: form.tile_size,
          device: form.device,
        },
      }),
    )
    await store.savePreferences({ autolabel: { ...form } })
    store.dialog = null
    ElMessage.success(`${t('autoLabel')} · ${t('jobQueued')}`)
  })
  busy.value = false
}
</script>
<template>
  <AppDialog
    name="autoLabel"
    :title="t('autoLabel')"
    icon="sparkle"
    width="520px"
    :busy="busy"
    :can-submit="canSubmit"
    :submit-label="t('run')"
    @open="open"
    @submit="submit"
  >
    <div class="dialog-context">
      <Icon name="image" :size="14" />{{ store.activeDataset?.name }}
      <span class="mono muted">{{ store.activeDataset?.data.crs }}</span>
    </div>
    <div class="field">
      <span>{{ t('model') }}</span>
      <div class="inline-control">
        <el-select
          v-model="form.model"
          :placeholder="t('noModel')"
          :aria-label="t('model')"
          @change="useDefaults"
          ><el-option
            v-for="item in store.models"
            :key="item.id"
            :label="item.name"
            :value="item.id"
            :disabled="!item.available"
            ><span class="option-main">{{ item.name }}</span
            ><span class="option-sub mono">{{ item.architecture }}</span></el-option
          ></el-select
        >
        <button class="button" type="button" :disabled="installing" @click="installModel">
          <span v-if="installing" class="spinner small" /><Icon v-else name="add" :size="14" />{{
            t('addModel')
          }}
        </button>
      </div>
    </div>
    <div v-if="model" class="model-card">
      <dl class="property-list">
        <dt>{{ t('architecture') }}</dt>
        <dd>
          <span class="mono">{{ model.architecture }}</span>
          <span class="muted"> · {{ (model.input_size || []).join('×') }}</span>
          <span v-if="model.classes?.length" class="muted"> · {{ model.classes?.join(', ') }}</span>
          <span v-if="model.scope === 'bundled'" class="chip">{{ t('bundled') }}</span>
        </dd>
        <dt>SHA-256</dt>
        <dd class="mono small">{{ model.sha256 }}</dd>
        <dt>{{ t('modelSource') }}</dt>
        <dd>{{ model.source }}</dd>
        <dt>{{ t('modelLicense') }}</dt>
        <dd>
          <span v-if="model.scope === 'bundled'">{{ licenseLabel(model.license) }}</span>
          <el-select
            v-else
            :model-value="model.license"
            :aria-label="t('modelLicense')"
            @change="setLicense"
            ><el-option
              v-for="item in licenses"
              :key="item"
              :label="licenseLabel(item)"
              :value="item"
          /></el-select>
        </dd>
      </dl>
      <button
        v-if="model.scope === 'user'"
        class="link-button danger-text"
        type="button"
        @click="removeModel"
      >
        {{ t('remove') }}
      </button>
    </div>
    <div class="field-row">
      <div class="field">
        <span>{{ t('inferenceMode') }}</span>
        <div class="segmented">
          <button
            type="button"
            :class="{ active: form.mode === 'overview' }"
            @click="form.mode = 'overview'"
          >
            {{ t('overviewMode') }}
          </button>
          <button
            type="button"
            :class="{ active: form.mode === 'tiled' }"
            @click="form.mode = 'tiled'"
          >
            {{ t('tiledMode') }}
          </button>
        </div>
      </div>
      <div class="field">
        <span>{{ t('device') }}</span>
        <div class="segmented">
          <button
            type="button"
            :disabled="!store.gpuAvailable"
            :class="{ active: form.device === 'cuda:0' }"
            @click="form.device = 'cuda:0'"
          >
            GPU
          </button>
          <button
            type="button"
            :class="{ active: form.device === 'cpu' }"
            @click="form.device = 'cpu'"
          >
            CPU
          </button>
        </div>
      </div>
    </div>
    <div class="field-row">
      <label class="field">
        <span>{{ t('confidence') }}</span>
        <el-input-number
          v-model="form.confidence"
          :min="0.01"
          :max="1"
          :step="0.05"
          :precision="2"
          controls-position="right"
          :aria-label="t('confidence')"
        />
      </label>
      <label class="field">
        <span>{{ t('iou') }}</span>
        <el-input-number
          v-model="form.iou"
          :min="0.01"
          :max="1"
          :step="0.05"
          :precision="2"
          controls-position="right"
          :aria-label="t('iou')"
        />
      </label>
      <label v-if="form.mode === 'tiled'" class="field">
        <span>{{ t('tileSize') }} <small class="unit">px</small></span>
        <el-input-number
          v-model="form.tile_size"
          :min="256"
          :max="32768"
          :step="256"
          controls-position="right"
          :aria-label="t('tileSize')"
        />
      </label>
    </div>
  </AppDialog>
</template>
