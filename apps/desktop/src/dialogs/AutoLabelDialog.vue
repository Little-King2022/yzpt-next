<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { confirmAction } from '../app/confirm'
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useWorkbench, type ModelAddin } from '../stores/workbench'
import { api, ensureOk, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AppDialog from './AppDialog.vue'

const store = useWorkbench(),
  busy = ref(false),
  installing = ref(false)
const form = reactive({
  model: '',
  mode: 'overview' as 'overview' | 'tiled',
  confidence: 0.45,
  iou: 0.25,
  tile_size: 4096,
  device: 'cuda:0' as 'cuda:0' | 'cpu',
})
const model = computed(() => store.models.find((item) => item.id === form.model))
const modelMetric = computed(
  () => (model.value?.evaluation?.metrics as Record<string, number> | undefined)?.map50,
)
const canSubmit = computed(() => !!model.value?.available && !!store.datasetId)
function useDefaults(id: string) {
  const entry = store.models.find((item) => item.id === id)
  if (entry) Object.assign(form, { confidence: entry.confidence, iou: entry.iou })
}
async function open() {
  const defaults = await store.perform(async () => {
    await store.loadModels()
    return unwrap(await api().GET('/api/v1/cv/models/defaults'))
  })
  const saved = (store.preferences.autolabel || {}) as Partial<typeof form>
  const available = store.models.filter((item) => item.available)
  const remembered = available.some((item) => item.id === saved.model)
  const tracked = defaults?.defaults['task:plot_segmentation']
  const preferred = available.find((item) => item.id === tracked)?.id
  Object.assign(form, {
    model: preferred || (remembered ? saved.model : available[0]?.id || ''),
    mode: saved.mode || 'overview',
    tile_size: saved.tile_size ?? 4096,
    device: store.gpuAvailable ? saved.device || 'cuda:0' : 'cpu',
  })
  if (remembered && !preferred)
    Object.assign(form, { confidence: saved.confidence ?? 0.45, iou: saved.iou ?? 0.25 })
  else useDefaults(form.model)
}
async function installModel() {
  const paths = await window.yzpt.dialogs.open('model')
  if (!paths[0]) return
  installing.value = true
  await store.perform(async () => {
    const installed = unwrap(
      await api().POST('/api/v1/models:install', { body: { path: paths[0], mode: 'selected' } }),
    )
    await store.loadModels()
    form.model = installed.id
    useDefaults(installed.id)
  })
  installing.value = false
}
async function removeModel() {
  const entry = model.value
  if (!entry) return
  try {
    await confirmAction(entry.name, `${t('remove')}「${entry.name}」`, {
      type: 'warning',
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
      confirmButtonClass: 'el-button--danger',
    })
  } catch {
    return
  }
  await store.perform(async () => {
    ensureOk(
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
        <YSelect
          v-model="form.model"
          :options="
            store.models.map((item) => ({
              value: item.id,
              label: item.name,
              hint: item.architecture,
              disabled: !item.available,
            }))
          "
          :placeholder="t('noModel')"
          :aria-label="t('model')"
          width="100%"
          @change="useDefaults"
        />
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
        <dt>{{ t('version') }}</dt>
        <dd>{{ model.family ?? model.architecture }} · v{{ model.version }}</dd>
        <template v-if="model.evaluation?.metrics">
          <dt>mAP50</dt>
          <dd>{{ modelMetric ?? '—' }}</dd>
        </template>
        <template v-if="Object.keys(model.applicability ?? {}).length">
          <dt>{{ t('scope') }}</dt>
          <dd>
            {{
              Object.values(model.applicability ?? {})
                .filter(Boolean)
                .join(' · ')
            }}
          </dd>
        </template>
        <dt>SHA-256</dt>
        <dd class="mono small">{{ model.sha256 }}</dd>
        <dt>{{ t('modelSource') }}</dt>
        <dd>{{ model.source }}</dd>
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
