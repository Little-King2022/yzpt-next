<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import YSelect from '../../ui/YSelect.vue'
import { confirmAction } from '../../app/confirm'
import { useModelops, type CvModel } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { formatNumber, mt, mtOr, type ModelopsKey } from '../zh-CN'
import { headlineMetric } from '../metrics'

const store = useModelops(),
  workbench = useWorkbench()
/** Algorithm slots whose model can be switched; tasks follow legacy_models/catalog.py. */
const SLOTS: { slot: string; task: string; generic: string }[] = [
  { slot: 'task:plot_segmentation', task: 'plot_segmentation', generic: 'instance_segmentation' },
  { slot: 'task:semantic_segmentation', task: 'semantic_segmentation', generic: 'semantic_segmentation' },
  { slot: 'legacy:tiller_count', task: 'tiller_detection', generic: 'object_detection' },
  { slot: 'legacy:disease_detection', task: 'disease_detection', generic: 'object_detection' },
  { slot: 'legacy:insect_detection', task: 'insect_detection', generic: 'object_detection' },
  { slot: 'legacy:phenology_stage', task: 'phenology_classification', generic: 'image_classification' },
  { slot: 'legacy:growth_stage', task: 'growth_stage_classification', generic: 'image_classification' },
]
const slotLabel = (slot: string) => mt(slot.replace(':', '_') as ModelopsKey)
const emptyDefault = (slot: string) => mt(slot === 'task:semantic_segmentation' ? 'noDefault' : 'builtIn')
const choice = ref<Record<string, string>>({})
const models = computed(() =>
  [...store.models].sort((a, b) => Number(a.scope === 'bundled') - Number(b.scope === 'bundled')),
)
const slotsFor = (model: CvModel) =>
  SLOTS.filter((item) => model.task === item.task || model.task === item.generic).map((item) => ({
    value: item.slot,
    label: slotLabel(item.slot),
  }))
const defaultsFor = (model: CvModel) =>
  Object.entries(store.defaults.defaults)
    .filter(([, id]) => id === model.id)
    .map(([slot]) => slotLabel(slot))
const headline = (model: CvModel) => {
  return headlineMetric(model.evaluation?.metrics as Record<string, number> | undefined)
}
const applicability = (model: CvModel) => Object.values(model.applicability ?? {}).filter((value) =>
  typeof value === 'string' || typeof value === 'number').join(' · ')
async function makeDefault(model: CvModel) {
  const slot = choice.value[model.id] || slotsFor(model)[0]?.value
  if (!slot) return
  try {
    await confirmAction(`${slotLabel(slot)} → ${model.name}`, mt('setDefault'))
  } catch {
    return
  }
  const entry = await workbench.perform(() =>
    store.setDefault({
      slot,
      model_id: model.id,
      reason: '',
      task_id: String(model.lineage?.task_id ?? '') || null,
    }),
  )
  if (entry) ElMessage.success(`${mt('defaultChanged')}：${slotLabel(slot)}`)
}
async function restore(slot: string) {
  try {
    await confirmAction(`${slotLabel(slot)} → ${emptyDefault(slot)}`, mt('restoreDefault'))
  } catch {
    return
  }
  const entry = await workbench.perform(() => store.setDefault({ slot, model_id: null, reason: '' }))
  if (entry) ElMessage.success(`${mt('defaultChanged')}：${slotLabel(slot)}`)
}
const history = computed(() => [...store.defaults.history].reverse().slice(0, 30))
const modelName = (id: string | null | undefined, slot: string) =>
  id ? (store.models.find((item) => item.id === id)?.name ?? id) : emptyDefault(slot)
</script>

<template>
  <div class="cv-view">
    <div v-if="!models.length" class="empty">
      <Icon name="cube" :size="26" />
      <span>{{ mt('noModels') }}</span>
    </div>
    <table v-else class="cv-table">
      <thead>
        <tr>
          <th>{{ mt('models') }}</th>
          <th>{{ mt('taskType') }}</th>
          <th>{{ mt('family') }}</th>
          <th class="num">{{ mt('version') }}</th>
          <th>{{ mt('inputSize') }}</th>
          <th>{{ mt('applicabilityRange') }}</th>
          <th class="num">mAP50 / Top-1 / mIoU</th>
          <th>{{ mt('defaultFor') }}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <tr v-for="model in models" :key="model.id">
          <td>
            {{ model.name }}
            <span class="status-tag">{{ mt(model.scope === 'bundled' ? 'bundled' : 'user') }}</span>
            <span v-if="!model.available" class="status-tag warning">—</span>
          </td>
          <td>{{ mtOr(model.task) }}</td>
          <td>{{ model.family ?? model.architecture }}</td>
          <td class="num">{{ model.version }}</td>
          <td>{{ (model.input_size ?? []).join('×') || '—' }}</td>
          <td :title="applicability(model) || model.source">{{ applicability(model) || '—' }}</td>
          <td class="num">
            <template v-if="headline(model) !== undefined">{{ formatNumber(headline(model)) }}</template>
            <span v-else class="status-tag">{{ mt('unverified') }}</span>
          </td>
          <td>
            <span v-for="label in defaultsFor(model)" :key="label" class="status-tag passed">{{ label }}</span>
          </td>
          <td class="actions">
            <template v-if="model.scope === 'user' && slotsFor(model).length">
              <YSelect
                :model-value="choice[model.id] || slotsFor(model)[0].value"
                :options="slotsFor(model)"
                variant="ghost"
                :aria-label="mt('defaultSlot')"
                @update:model-value="(value: string) => (choice[model.id] = value)"
              />
              <button type="button" class="button small" :disabled="!model.available" @click="makeDefault(model)">
                {{ mt('setDefault') }}
              </button>
            </template>
          </td>
        </tr>
      </tbody>
    </table>

    <template v-if="Object.keys(store.defaults.defaults).length">
      <h3>{{ mt('defaultSlot') }}</h3>
      <table class="cv-table">
        <tbody>
          <tr v-for="(id, slot) in store.defaults.defaults" :key="slot">
            <td>{{ slotLabel(String(slot)) }}</td>
            <td>{{ modelName(id, String(slot)) }}</td>
            <td class="actions">
              <button type="button" class="button small" @click="restore(String(slot))">{{ mt('restoreDefault') }}</button>
            </td>
          </tr>
        </tbody>
      </table>
    </template>
    <template v-if="history.length">
      <h3>{{ mt('defaultsHistory') }}</h3>
      <table class="cv-table">
        <tbody>
          <tr v-for="entry in history" :key="String(entry.at) + String(entry.slot)">
            <td class="mono">{{ String(entry.at).slice(0, 19).replace('T', ' ') }}</td>
            <td>{{ slotLabel(String(entry.slot)) }}</td>
            <td>{{ modelName(entry.previous as string | null, String(entry.slot)) }} → {{ modelName(entry.model_id as string | null, String(entry.slot)) }}</td>
          </tr>
        </tbody>
      </table>
    </template>
  </div>
</template>

<style scoped src="./views.css"></style>
