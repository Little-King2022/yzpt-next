<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import Icon from '../app/Icon.vue'
import YNumber from '../ui/YNumber.vue'
import YSelect from '../ui/YSelect.vue'
import { useWorkbench } from '../stores/workbench'
import { usePhenotyping } from './data'
import { legacySubmitted, lt } from './legacy-zh-CN'

type Request = components['schemas']['LegacyModelRequest']
type Algorithm = components['schemas']['LegacyAlgorithmView']
const workbench = useWorkbench(),
  data = usePhenotyping()
const catalog = ref<Algorithm[]>([]),
  algorithm = ref<Request['algorithm']>('tiller_count')
const observations = ref<string[]>([]),
  inputs = reactive<Record<string, string>>({})
const confidence = ref(0.25),
  iou = ref(0.5),
  minPixels = ref(10),
  scope = ref('all')
const busy = ref(false),
  submitted = ref(false),
  count = ref(0)
const device = ref<Request['device']>('auto')
const pending = new Map<string, string>(),
  accepted = new Set<string>()
const selected = computed(() => catalog.value.find((item) => item.id === algorithm.value))
const context = computed(
  () => `${workbench.workspace.path}:${workbench.experimentId}:${workbench.observationId}`,
)
const canRun = computed(
  () =>
    !!selected.value?.available &&
    observations.value.length > 0 &&
    observations.value.every((id) => !!inputs[id]) &&
    !busy.value &&
    !submitted.value &&
    (scope.value !== 'selected' ||
      (observations.value.length === 1 &&
        observations.value[0] === workbench.observationId &&
        workbench.selectedIds.length > 0)),
)
const signature = computed(() =>
  JSON.stringify({
    context: context.value,
    observations: observations.value,
    inputs,
    algorithm: algorithm.value,
    confidence: confidence.value,
    iou: iou.value,
    device: device.value,
    pixels: minPixels.value,
    scope: scope.value,
    plots: workbench.selectedIds,
  }),
)
watch(signature, () => {
  submitted.value = false
  count.value = 0
  accepted.clear()
})
watch(
  context,
  () => {
    observations.value = workbench.observationId ? [workbench.observationId] : []
    for (const key of Object.keys(inputs)) delete inputs[key]
    pending.clear()
    if (workbench.workspace.path)
      void workbench.perform(async () => {
        catalog.value = unwrap(await api().GET('/api/v1/phenotyping/legacy-models'))
        await data.loadDatasets()
      })
  },
  { immediate: true },
)
function options(id: string) {
  return [
    { value: '', label: lt('noImage') },
    ...(data.datasets[id] || [])
      .filter(
        (item) =>
          item.data.meta?.data_role !== 'dsm' &&
          item.data.meta?.data_role !== 'plot_mask' &&
          Number(item.data.meta?.count || 0) >= 3,
      )
      .map((item) => ({ value: item.id, label: item.name })),
  ]
}
async function submit() {
  if (!canRun.value) return
  const boundContext = context.value
  busy.value = true
  try {
    await workbench.perform(async () => {
      for (const id of observations.value) {
        if (accepted.has(id)) continue
        const body: Request = {
          observation_id: id,
          dataset_id: inputs[id]!,
          algorithm: algorithm.value,
          model_id: selected.value?.model_id,
          device: device.value,
          confidence: confidence.value,
          iou: iou.value,
          min_valid_pixels: minPixels.value,
          name: '',
          plot_ids: scope.value === 'selected' ? [...workbench.selectedIds] : undefined,
        }
        const key = JSON.stringify(body)
        if (!pending.has(key)) pending.set(key, crypto.randomUUID())
        const job = unwrap(
          await api().POST('/api/v1/phenotyping/legacy-models:run', {
            body,
            headers: { 'Idempotency-Key': pending.get(key)! },
          }),
        )
        if (context.value !== boundContext) return
        pending.delete(key)
        accepted.add(id)
        count.value++
        if (!workbench.jobs.some((item) => item.id === job.id)) workbench.jobs.push(job)
      }
      submitted.value = accepted.size === observations.value.length
      if (submitted.value) ElMessage.success(legacySubmitted(count.value))
    })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="ph-compute-layout legacy-models-panel">
    <div class="ph-stack">
      <section class="ph-card">
        <header>
          <Icon name="beaker" :size="15" />
          <h2>{{ lt('algorithms') }}</h2>
          <span class="ph-count">{{ catalog.length }}</span>
        </header>
        <div class="legacy-model-grid">
          <button
            v-for="item in catalog"
            :key="item.id"
            class="legacy-model-card"
            :class="{ active: algorithm === item.id }"
            :disabled="busy"
            @click="algorithm = item.id"
          >
            <span class="legacy-model-heading"
              ><Icon
                :name="item.output_kind === 'classification' ? 'leaf_two' : 'camera'"
                :size="18"
              /><strong>{{ item.name }}</strong></span
            >
            <span class="legacy-model-kind">{{ lt(item.output_kind) }}</span>
            <span class="legacy-model-state" :class="{ missing: !item.available }">{{
              item.available ? lt('ready') : lt('unavailable')
            }}</span>
          </button>
          <span v-if="!catalog.length" class="ph-section-label">{{ lt('noAlgorithms') }}</span>
        </div>
      </section>
      <section class="ph-card">
        <header>
          <Icon name="image" :size="15" />
          <h2>{{ lt('inputs') }}</h2>
          <span class="ph-count">{{ observations.length }}</span>
        </header>
        <div class="ph-card-content">
          <div v-for="observation in data.observations" :key="observation.id" class="ph-source-row">
            <label class="ph-check"
              ><input
                v-model="observations"
                type="checkbox"
                :value="observation.id"
                :disabled="busy"
              /><strong>{{ observation.name }}</strong
              ><small>{{ String(observation.data.observed_at || '').slice(0, 10) }}</small></label
            >
            <YSelect
              v-if="observations.includes(observation.id)"
              v-model="inputs[observation.id]"
              :options="options(observation.id)"
              :aria-label="lt('sourceImage')"
              width="100%"
              :disabled="busy"
            />
          </div>
          <div v-if="!data.observations.length" class="ph-section-label">{{ lt('noInputs') }}</div>
        </div>
      </section>
    </div>
    <section class="ph-card">
      <header>
        <Icon name="settings" :size="15" />
        <h2>{{ lt('parameters') }}</h2>
        <span class="ph-count">{{
          selected?.output_kind === 'heuristic_mask' || device === 'cpu'
            ? lt('cpu')
            : device === 'cuda:0'
              ? lt('cuda')
              : lt('autoDevice')
        }}</span>
      </header>
      <div class="ph-card-content ph-stack">
        <div class="legacy-model-status">{{ lt('unverified') }}</div>
        <label class="ph-field"
          ><span>{{ lt('device') }}</span
          ><YSelect
            v-model="device"
            :options="[
              { value: 'auto', label: lt('autoDevice') },
              { value: 'cuda:0', label: lt('cuda') },
              { value: 'cpu', label: lt('cpu') },
            ]"
            width="100%"
            :disabled="busy || selected?.output_kind === 'heuristic_mask'"
            :aria-label="lt('device')"
        /></label>
        <div v-if="selected?.model_id" class="ph-field">
          <span>{{ lt('model') }}</span
          ><code class="legacy-model-id">{{ selected.model_id }}</code>
        </div>
        <div v-if="selected?.classes.length" class="ph-field">
          <span>{{ lt('classes') }}</span>
          <div class="ph-inline">
            <span v-for="label in selected.classes" :key="label" class="ph-count">{{ label }}</span>
          </div>
        </div>
        <template v-if="selected?.output_kind === 'detection'">
          <label class="ph-field"
            ><span>{{ lt('confidence') }}</span
            ><YNumber
              v-model="confidence"
              :min="0.01"
              :max="1"
              :step="0.01"
              :precision="2"
              width="100%"
              :disabled="busy"
              :aria-label="lt('confidence')"
          /></label>
          <label class="ph-field"
            ><span>{{ lt('iou') }}</span
            ><YNumber
              v-model="iou"
              :min="0.01"
              :max="1"
              :step="0.01"
              :precision="2"
              width="100%"
              :disabled="busy"
              :aria-label="lt('iou')"
          /></label>
        </template>
        <label class="ph-field"
          ><span>{{ lt('minPixels') }}</span
          ><YNumber
            v-model="minPixels"
            :min="1"
            :step="1"
            width="100%"
            :disabled="busy"
            :aria-label="lt('minPixels')"
        /></label>
        <label class="ph-field"
          ><span>{{ lt('scope') }}</span
          ><YSelect
            v-model="scope"
            :options="[
              { value: 'all', label: lt('all') },
              { value: 'selected', label: lt('selected') },
            ]"
            width="100%"
            :disabled="busy"
            :aria-label="lt('scope')"
        /></label>
        <button class="button primary ph-submit" :disabled="!canRun" @click="submit">
          <Icon :name="busy ? 'arrow_sync' : submitted ? 'checkmark' : 'beaker'" :size="15" />{{
            busy ? lt('submitting') : lt('run')
          }}
        </button>
        <button v-if="count" class="button ph-submit" @click="workbench.openDocument('tasks')">
          <Icon name="task_list_square_ltr" :size="15" />{{ lt('tasks') }} · {{ count }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.legacy-model-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  padding: 16px;
}
.legacy-model-card {
  position: relative;
  display: grid;
  gap: 10px;
  text-align: left;
  padding: 15px 13px;
  border: 1px solid var(--yz-border);
  border-radius: 9px;
  color: var(--yz-text);
  background: var(--yz-panel);
  cursor: pointer;
  transition:
    border-color 0.15s,
    background 0.15s;
}
.legacy-model-card.active {
  border-color: color-mix(in srgb, var(--ph-green) 60%, var(--yz-border));
  background: color-mix(in srgb, var(--ph-green) 5%, var(--yz-panel));
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--ph-green) 12%, transparent);
}
.legacy-model-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--ph-green);
}
.legacy-model-heading strong {
  color: var(--yz-text);
  font-size: 12px;
  font-weight: 600;
}
.legacy-model-kind {
  font-size: 10px;
  color: var(--yz-muted);
}
.legacy-model-state {
  font-size: 10px;
  color: var(--ph-green);
}
.legacy-model-state.missing {
  color: var(--yz-muted);
}
.legacy-model-status {
  justify-self: start;
  font-size: 10px;
  color: #ad7828;
  padding: 5px 8px;
  border-radius: 5px;
  background: color-mix(in srgb, #c69238 9%, var(--yz-panel));
}
.legacy-model-id {
  font-size: 11px;
  color: var(--yz-muted);
  overflow-wrap: anywhere;
}
</style>
