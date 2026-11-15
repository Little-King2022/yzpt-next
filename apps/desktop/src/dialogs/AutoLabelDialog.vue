<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useWorkbench, type ModelEntry } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AppDialog from './AppDialog.vue'

const store = useWorkbench(),
  busy = ref(false),
  inspecting = ref(false)
const licenses: ModelEntry['license'][] = [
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
const model = computed(() => store.models.find((item) => item.path === form.model))
const canSubmit = computed(() => !!model.value && !!store.datasetId)
function open() {
  const saved = (store.preferences.autolabel || {}) as Partial<typeof form>
  Object.assign(form, {
    model:
      saved.model && store.models.some((item) => item.path === saved.model)
        ? saved.model
        : store.models[0]?.path || '',
    mode: saved.mode || 'overview',
    confidence: saved.confidence ?? 0.45,
    iou: saved.iou ?? 0.25,
    tile_size: saved.tile_size ?? 4096,
    device: store.gpuAvailable ? saved.device || 'cuda:0' : 'cpu',
  })
}
async function addModel() {
  const paths = await window.yzpt.dialogs.open('model')
  if (!paths[0]) return
  inspecting.value = true
  await store.perform(async () => {
    const result = unwrap(await api().POST('/api/v1/models:inspect', { body: { path: paths[0] } }))
    const entry: ModelEntry = {
      path: paths[0],
      name: result.name,
      sha256: result.sha256,
      source: result.source,
      license: 'LicenseRef-Private-Evaluation',
    }
    await store.savePreferences({
      models: [entry, ...store.models.filter((item) => item.path !== entry.path)],
    })
    form.model = entry.path
  })
  inspecting.value = false
}
async function setLicense(value: ModelEntry['license']) {
  if (!model.value) return
  const updated = { ...model.value, license: value }
  await store.perform(() =>
    store.savePreferences({
      models: store.models.map((item) => (item.path === updated.path ? updated : item)),
    }),
  )
}
async function removeModel() {
  if (!model.value) return
  const path = model.value.path
  await store.perform(() =>
    store.savePreferences({ models: store.models.filter((item) => item.path !== path) }),
  )
  form.model = store.models[0]?.path || ''
}
async function submit() {
  const entry = model.value
  if (!entry) return
  busy.value = true
  await store.perform(async () => {
    await window.yzpt.dialogs.recent(entry.path)
    unwrap(
      await api().POST('/api/v1/plots:auto-label', {
        body: {
          dataset_id: store.datasetId,
          model_path: entry.path,
          model_sha256: entry.sha256,
          model_source: entry.source,
          model_license: entry.license,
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
        <el-select v-model="form.model" :placeholder="t('noModel')" :aria-label="t('model')"
          ><el-option
            v-for="item in store.models"
            :key="item.path"
            :label="item.name"
            :value="item.path"
            ><span class="option-main">{{ item.name }}</span
            ><span class="option-sub mono">{{ item.sha256.slice(0, 10) }}</span></el-option
          ></el-select
        >
        <button class="button" type="button" :disabled="inspecting" @click="addModel">
          <span v-if="inspecting" class="spinner small" /><Icon v-else name="add" :size="14" />{{
            t('addModel')
          }}
        </button>
      </div>
    </div>
    <div v-if="model" class="model-card">
      <dl class="property-list">
        <dt>SHA-256</dt>
        <dd class="mono small">{{ model.sha256 }}</dd>
        <dt>{{ t('modelSource') }}</dt>
        <dd>{{ model.source }}</dd>
        <dt>{{ t('modelLicense') }}</dt>
        <dd>
          <el-select
            :model-value="model.license"
            :aria-label="t('modelLicense')"
            @change="setLicense"
            ><el-option
              v-for="item in licenses"
              :key="item"
              :label="item === 'LicenseRef-Private-Evaluation' ? t('privateEvaluation') : item"
              :value="item"
          /></el-select>
        </dd>
      </dl>
      <button class="link-button danger-text" type="button" @click="removeModel">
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
