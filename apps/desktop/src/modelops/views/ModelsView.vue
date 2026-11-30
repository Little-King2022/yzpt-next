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
const tab = ref<'list' | 'defaults'>('list')
const taskFilter = ref<string>('all')
const taskFilters = [
  { id: 'all', label: mt('allTasks') },
  { id: 'object_detection', label: mt('object_detection') },
  { id: 'instance_segmentation', label: mt('instance_segmentation') },
  { id: 'semantic_segmentation', label: mt('semantic_segmentation') },
  { id: 'image_classification', label: mt('image_classification') },
]
const matchesFilter = (model: CvModel) => {
  if (taskFilter.value === 'all') return true
  if (model.task === taskFilter.value) return true
  return SLOTS.some(
    (item) => item.generic === taskFilter.value && (model.task === item.task || model.task === item.generic),
  )
}
const models = computed(() =>
  [...store.models]
    .filter(matchesFilter)
    .sort((a, b) => Number(a.scope === 'bundled') - Number(b.scope === 'bundled')),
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
const deleting = ref('')
async function remove(model: CvModel) {
  if (model.scope !== 'user' || defaultsFor(model).length) return
  try {
    await confirmAction(`${mt('deleteModel')}「${model.name}」？`, '', {
      confirmButtonText: mt('remove'),
      cancelButtonText: mt('cancel'),
      type: 'warning',
      danger: true,
    })
  } catch {
    return
  }
  deleting.value = model.id
  const removed = await workbench.perform(() => store.deleteModel(model.id))
  deleting.value = ''
  if (removed) ElMessage.success(`${mt('modelDeleted')}：${model.name}`)
}
const history = computed(() => [...store.defaults.history].reverse().slice(0, 30))
const modelName = (id: string | null | undefined, slot: string) =>
  id ? (store.models.find((item) => item.id === id)?.name ?? id) : emptyDefault(slot)
</script>

<template>
  <div class="cv-view">
    <div class="models-bar">
      <div class="sub-switch">
        <button type="button" :class="{ active: tab === 'list' }" @click="tab = 'list'">
          {{ mt('modelListTab') }} · {{ store.models.length }}
        </button>
        <button type="button" :class="{ active: tab === 'defaults' }" @click="tab = 'defaults'">
          {{ mt('defaultSlotsTab') }} · {{ Object.keys(store.defaults.defaults).length }}
        </button>
      </div>
      <div v-if="tab === 'list'" class="filter-pills">
        <button
          v-for="item in taskFilters"
          :key="item.id"
          type="button"
          class="filter-pill"
          :class="{ active: taskFilter === item.id }"
          @click="taskFilter = item.id"
        >
          {{ item.label }}
        </button>
      </div>
    </div>

    <template v-if="tab === 'list'">
      <div v-if="!models.length" class="empty">
        <Icon name="cube" :size="26" />
        <span>{{ mt('noModels') }}</span>
      </div>
      <div v-else class="model-cards">
        <article v-for="model in models" :key="model.id" class="model-card">
          <div class="model-head">
            <Icon name="cube" :size="16" />
            <strong>{{ model.name }}</strong>
            <span class="status-tag">{{ mt(model.scope === 'bundled' ? 'bundled' : 'user') }}</span>
            <span v-if="!model.available" class="status-tag warning">—</span>
            <span
              v-for="label in defaultsFor(model)"
              :key="label"
              class="status-tag passed"
              >{{ label }}</span
            >
          </div>
          <div class="model-meta">
            <span>{{ mtOr(model.task) }}</span>
            <span>{{ model.family ?? model.architecture }}</span>
            <span>v{{ model.version }}</span>
            <span>{{ (model.input_size ?? []).join('×') || '—' }}</span>
            <span>{{
              headline(model) !== undefined ? formatNumber(headline(model)) : mt('unverified')
            }}</span>
            <span v-if="applicability(model)" class="scope">{{ applicability(model) }}</span>
          </div>
          <div v-if="model.scope === 'user'" class="model-actions">
            <template v-if="slotsFor(model).length">
              <YSelect
                :model-value="choice[model.id] || slotsFor(model)[0].value"
                :options="slotsFor(model)"
                variant="ghost"
                :aria-label="mt('defaultSlot')"
                @update:model-value="(value: string) => (choice[model.id] = value)"
              />
              <button
                type="button"
                class="button small"
                :disabled="!model.available"
                @click="makeDefault(model)"
              >
                {{ mt('setDefault') }}
              </button>
            </template>
            <button
              type="button"
              class="agent-icon-button small model-delete"
              :data-model="model.id"
              :disabled="defaultsFor(model).length > 0 || deleting === model.id"
              :aria-label="`${mt('deleteModel')} ${model.name}`"
              :title="
                defaultsFor(model).length
                  ? `${mt('defaultFor')}：${defaultsFor(model).join('、')}`
                  : mt('deleteModel')
              "
              @click="remove(model)"
            >
              <Icon name="delete" :size="14" />
            </button>
          </div>
        </article>
      </div>
    </template>

    <template v-else>
      <h3>{{ mt('defaultSlot') }}</h3>
      <div class="scroll-table">
        <table class="cv-table">
          <tbody>
            <tr v-for="item in SLOTS" :key="item.slot">
              <td>{{ slotLabel(item.slot) }}</td>
              <td>
                <span v-if="store.defaults.defaults[item.slot]" class="status-tag passed">
                  {{ modelName(store.defaults.defaults[item.slot], item.slot) }}
                </span>
                <span v-else class="status-tag">{{ emptyDefault(item.slot) }}</span>
              </td>
              <td class="actions">
                <button
                  v-if="store.defaults.defaults[item.slot]"
                  type="button"
                  class="button small"
                  @click="restore(item.slot)"
                >
                  {{ mt('restoreDefault') }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <details v-if="history.length" class="history-details" open>
        <summary>{{ mt('defaultsHistory') }}（{{ history.length }}）</summary>
        <div class="scroll-table">
          <table class="cv-table">
            <tbody>
              <tr v-for="entry in history" :key="String(entry.at) + String(entry.slot)">
                <td class="mono">{{ String(entry.at).slice(0, 19).replace('T', ' ') }}</td>
                <td>{{ slotLabel(String(entry.slot)) }}</td>
                <td>
                  {{ modelName(entry.previous as string | null, String(entry.slot)) }} →
                  {{ modelName(entry.model_id as string | null, String(entry.slot)) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </template>
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.models-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.sub-switch {
  display: inline-flex;
  gap: 3px;
  padding: 3px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.sub-switch button {
  height: 26px;
  padding: 0 10px;
  border: 0;
  border-radius: calc(var(--yz-radius) - 2px);
  background: transparent;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  cursor: pointer;
}
.sub-switch button.active {
  background: var(--yz-panel);
  color: var(--yz-text);
  font-weight: 500;
}
.filter-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.filter-pill {
  height: 26px;
  padding: 0 9px;
  border: 1px solid var(--yz-border);
  border-radius: 999px;
  background: transparent;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  cursor: pointer;
}
.filter-pill.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.model-cards {
  display: grid;
  gap: 8px;
}
.model-card {
  display: grid;
  gap: 6px;
  padding: 11px 13px;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  background: var(--yz-bg);
  transition:
    border-color 140ms var(--yz-ease),
    box-shadow 140ms var(--yz-ease);
}
.model-card:hover {
  border-color: var(--yz-border-strong);
  box-shadow: var(--yz-shadow-sm);
}
.model-head,
.model-meta,
.model-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
}
.model-head strong {
  font-size: var(--yz-fs-sm);
}
.model-meta {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.model-actions {
  justify-content: flex-end;
  padding-top: 4px;
  border-top: 1px solid var(--yz-border);
}
.model-delete:hover:not(:disabled) {
  color: var(--yz-danger);
}
.model-delete:disabled {
  opacity: 0.45;
  cursor: default;
}
.history-details {
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.history-details summary {
  cursor: pointer;
  margin-bottom: 6px;
}
</style>
