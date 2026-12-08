<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { confirmAction } from '../../app/confirm'
import {
  useModelops,
  type CandidateReference,
  type HubDataset,
  type HubModel,
  type OverviewSubView,
} from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { formatNumber, mt, mtOr, type ModelopsKey } from '../zh-CN'
import { headlineMetric } from '../metrics'
import ModelOpsAiAdvice from '../ModelOpsAiAdvice.vue'
import ApplicabilityView from './ApplicabilityView.vue'

const props = defineProps<{ agentic?: boolean }>()
const store = useModelops(),
  workbench = useWorkbench()
const query = ref(''),
  searching = ref(false),
  models = ref<HubModel[]>([]),
  datasets = ref<HubDataset[]>([])
const detail = computed(() => store.detail)
const task = computed(() => detail.value?.task)
const scope = computed(() =>
  [
    task.value?.applicability.crop,
    task.value?.applicability.view,
    task.value?.applicability.sensor,
  ]
    .filter(Boolean)
    .join(' · '),
)
const localModels = computed(() => {
  const released = new Map(
    detail.value?.releases.flatMap((record, index) =>
      record.data.action === 'register' ? [[record.data.model_id, index] as const] : [],
    ),
  )
  return store.models
    .filter(
      (item) =>
        item.task === task.value?.task_type ||
        (task.value?.task_type === 'object_detection' && item.task.endsWith('_detection')) ||
        (task.value?.task_type === 'image_classification' &&
          item.task.endsWith('_classification')),
    )
    .sort((a, b) => (released.get(b.id) ?? -1) - (released.get(a.id) ?? -1))
    .slice(0, 12)
})
const references = computed(() => (task.value?.references ?? []) as CandidateReference[])
const latestCheck = computed(() => detail.value?.applicability_checks.at(-1))
const adviceFingerprint = computed(() => {
  const current = detail.value
  if (!current) return ''
  return [
    current.task.updated_at,
    current.datasets.length,
    current.snapshots.length,
    current.splits.length,
    current.training_runs.length,
    current.candidates.length,
    current.evaluations.length,
    current.applicability_checks.length,
    store.runtime?.state ?? '',
  ].join(':')
})
const recorded = (source: string, id: string) =>
  references.value.some((item) => item.source === source && item.id === id)
const subTabs = computed<{ id: OverviewSubView; label: string; count?: number }[]>(() => [
  { id: 'summary', label: mt('summarySub') },
  { id: 'search', label: mt('search'), count: references.value.length },
  {
    id: 'applicability',
    label: mt('applicability'),
    count: detail.value?.applicability_checks.length ?? 0,
  },
])
const ACTION_PRIORITY: Record<string, number> = {
  import_dataset: 0,
  review_annotations: 1,
  create_snapshot: 2,
  create_split: 3,
  install_runtime: 4,
  start_training: 5,
  resume_training: 5,
  watch_training: 6,
  evaluate_candidate: 7,
  register_candidate: 8,
  search_models: 9,
  check_applicability: 10,
}
const sortedActions = computed(() =>
  [...(detail.value?.readiness.actions ?? [])].sort(
    (a, b) => (ACTION_PRIORITY[a.code] ?? 99) - (ACTION_PRIORITY[b.code] ?? 99),
  ),
)

async function runReadinessAction(code: string, action: string | null | undefined) {
  if (code === 'install_runtime') {
    try {
      await confirmAction(`${mt('runtime')} · PyTorch · Ultralytics`, mt('installRuntime'))
    } catch {
      return
    }
    const job = await workbench.perform(store.installRuntime)
    if (job) ElMessage.success(mt('installSubmitted'))
    return
  }
  if (action) store.openView(action)
}

async function search() {
  searching.value = true
  try {
    const result = await workbench.perform(() =>
      Promise.all([
        store.searchHubModels(query.value.trim()),
        store.searchHubDatasets(query.value.trim()),
      ]),
    )
    if (result) [models.value, datasets.value] = result
  } finally {
    searching.value = false
  }
}
async function record(source: 'library' | 'huggingface', id: string, note = '') {
  if (recorded(source, id)) return
  const next = [...references.value, { source, id, note }]
  const done = await workbench.perform(async () => {
    await store.updateReferences(next)
    return true
  })
  if (done) ElMessage.success(mt('candidateRecorded'))
}
async function remove(source: string, id: string) {
  await workbench.perform(() =>
    store.updateReferences(
      references.value.filter((item) => item.source !== source || item.id !== id),
    ),
  )
}
const compact = (value: number | null | undefined) =>
  value == null ? '—' : new Intl.NumberFormat('zh-CN', { notation: 'compact' }).format(value)
const metric = (item: (typeof store.models)[number]) =>
  headlineMetric(item.evaluation?.metrics as Record<string, number> | undefined)
const openUrl = (url: string) => workbench.perform(() => window.yzpt.shell.openExternal(url))
</script>

<template>
  <div v-if="detail && task" class="cv-view discovery-view">
    <div class="sub-switch" role="tablist" :aria-label="mt('overview')">
      <button
        v-for="tab in subTabs"
        :key="tab.id"
        type="button"
        role="tab"
        :aria-selected="store.overviewSub === tab.id"
        :class="{ active: store.overviewSub === tab.id }"
        @click="store.overviewSub = tab.id"
      >
        <span>{{ tab.label }}</span>
        <span v-if="tab.count" class="sub-count">{{ tab.count }}</span>
      </button>
    </div>

    <template v-if="store.overviewSub === 'summary'">
      <section v-if="references.length || latestCheck" class="summary-links">
        <button
          v-if="latestCheck"
          type="button"
          class="summary-link"
          @click="store.overviewSub = 'applicability'"
        >
          <Icon name="target" :size="15" />
          <span>{{ mt('applicability') }}</span>
          <strong>{{ mt(latestCheck.verdict) }}</strong>
        </button>
        <button
          v-if="references.length"
          type="button"
          class="summary-link"
          @click="store.overviewSub = 'search'"
        >
          <Icon name="search" :size="15" />
          <span>{{ mt('recordedCandidates') }}</span>
          <strong>{{ references.length }}</strong>
        </button>
      </section>

      <section v-if="detail.readiness.blockers.length" class="panel blockers">
        <h3>{{ mt('blockers') }}</h3>
        <div v-for="item in detail.readiness.blockers" :key="item" class="blocker">
          <Icon name="warning" :size="15" />
          <span>{{ item }}</span>
        </div>
      </section>

      <section v-if="sortedActions.length" class="panel">
        <div class="panel-head">
          <h3>{{ mt('nextStep') }}</h3>
          <button
            v-if="props.agentic"
            type="button"
            class="button small"
            @click="store.askAgent('根据当前任务事实推进下一步；缺少必要参数时再问我', true)"
          >
            {{ mt('askCvAgent') }}
          </button>
        </div>
        <button
          v-for="(item, index) in sortedActions"
          :key="item.code"
          type="button"
          class="next-action"
          :class="{ primary: index === 0 && (item.available || item.code === 'install_runtime') }"
          :disabled="!item.available && item.code !== 'install_runtime'"
          @click="runReadinessAction(item.code, item.action)"
        >
          <span class="action-badge">
            <Icon
              :name="item.available || item.code === 'install_runtime' ? 'arrow_right' : 'info'"
              :size="15"
            />
          </span>
          <span class="action-copy">
            <strong>{{ item.reason }}</strong>
            <small>{{ mtOr(item.stage) }}</small>
          </span>
        </button>
      </section>

      <section class="facts" :aria-label="mt('taskFacts')">
        <button type="button" class="fact-tile" @click="store.openView('datasets')">
          <span class="fact-label">{{ mt('datasets') }}</span>
          <strong class="fact-value">{{ detail.datasets.length }}</strong>
        </button>
        <button type="button" class="fact-tile" @click="store.openView('datasets')">
          <span class="fact-label">{{ mt('splits') }}</span>
          <strong class="fact-value">{{ detail.splits.length }}</strong>
        </button>
        <button type="button" class="fact-tile" @click="store.openView('training')">
          <span class="fact-label">{{ mt('training') }}</span>
          <strong class="fact-value">{{ detail.training_runs.length }}</strong>
        </button>
        <button type="button" class="fact-tile" @click="store.openView('evaluation')">
          <span class="fact-label">{{ mt('candidates') }}</span>
          <strong class="fact-value">{{ detail.candidates.length }}</strong>
        </button>
      </section>

      <details :key="task.id" class="objective">
        <summary>
          <span class="objective-heading">
            <span>{{ mt('objective') }}</span>
            <Icon name="chevron_down" :size="14" class="fold-chevron" />
          </span>
          <span class="objective-preview" aria-hidden="true">{{ task.description || task.name }}</span>
        </summary>
        <div class="objective-content">
          <p>{{ task.description || task.name }}</p>
          <div class="tag-row">
            <span class="status-tag">{{ mt(task.task_type as ModelopsKey) }}</span>
            <span v-for="name in task.classes" :key="name" class="status-tag">{{ name }}</span>
            <span v-if="scope" class="status-tag">{{ scope }}</span>
            <span v-if="task.origin.project_name" class="status-tag">{{
              task.origin.project_name
            }}</span>
          </div>
        </div>
      </details>

      <ModelOpsAiAdvice
        :task-id="task.id"
        :fingerprint="adviceFingerprint"
        :agentic="props.agentic"
      />
    </template>

    <template v-else-if="store.overviewSub === 'search'">
      <section v-if="references.length" class="panel">
        <h3>{{ mt('recordedCandidates') }}</h3>
        <div class="reference-list">
          <div v-for="item in references" :key="`${item.source}:${item.id}`" class="reference-row">
            <span class="status-tag">{{ item.source === 'library' ? mt('localModels') : 'HF' }}</span>
            <div class="reference-info">
              <strong>{{ item.id }}</strong>
              <span v-if="item.note" class="muted">{{ item.note }}</span>
            </div>
            <button
              type="button"
              class="agent-icon-button small"
              :title="mt('removeCandidate')"
              :aria-label="mt('removeCandidate')"
              @click="remove(item.source, item.id)"
            >
              <Icon name="dismiss" :size="13" />
            </button>
          </div>
        </div>
      </section>

      <section class="panel">
        <h3>{{ mt('localModels') }}</h3>
        <div v-if="!localModels.length" class="empty small">{{ mt('noModels') }}</div>
        <div v-else class="result-grid">
          <article v-for="item in localModels" :key="item.id" class="result-card">
            <header>
              <Icon name="cube" :size="16" />
              <strong>{{ item.name }}</strong>
              <span class="status-tag">{{ item.family ?? item.architecture }}</span>
            </header>
            <div class="tag-row">
              <span v-for="name in (item.classes ?? []).slice(0, 6)" :key="name" class="status-tag">{{
                name
              }}</span>
            </div>
            <div class="result-meta">
              <span>{{ mt('inputSize') }} {{ (item.input_size ?? []).join('×') || '—' }}</span>
              <span>{{
                metric(item) == null
                  ? mt('unverified')
                  : `mAP50 / Top-1 ${formatNumber(metric(item))}`
              }}</span>
            </div>
            <button
              type="button"
              class="button small"
              :disabled="recorded('library', item.id)"
              @click="record('library', item.id, item.source ?? '')"
            >
              {{ mt(recorded('library', item.id) ? 'candidateRecorded' : 'recordCandidate') }}
            </button>
          </article>
        </div>
      </section>

      <section class="panel hub-search">
        <h3>{{ mt('hubModels') }} / {{ mt('hubDatasets') }}</h3>
        <form class="search-row" @submit.prevent="search">
          <el-input v-model="query" :placeholder="mt('searchKeyword')" clearable />
          <button type="submit" class="button primary small" :disabled="searching">
            <Icon name="search" :size="14" />{{ mt('search') }}
          </button>
        </form>
        <div v-if="models.length" class="result-grid">
          <article v-for="item in models" :key="item.id" class="result-card">
            <header><Icon name="brain_circuit" :size="16" /><strong>{{ item.id }}</strong></header>
            <div class="tag-row">
              <span class="status-tag">{{ item.task ?? '—' }}</span>
              <span v-if="item.library" class="status-tag">{{ item.library }}</span>
              <span class="status-tag" :class="item.gated ? 'warning' : ''">{{
                item.gated ? mt('gated') : mt('public')
              }}</span>
            </div>
            <div class="result-meta">
              <span>{{ mt('downloads') }} {{ compact(item.downloads) }}</span>
              <span>{{ mt('likes') }} {{ compact(item.likes) }}</span>
              <span>{{ mt('license') }} {{ item.license ?? '—' }}</span>
            </div>
            <div class="card-actions">
              <button class="button small" type="button" @click="openUrl(item.url)">HF</button>
              <button
                class="button small"
                type="button"
                :disabled="recorded('huggingface', item.id)"
                @click="
                  record(
                    'huggingface',
                    item.id,
                    [item.task, item.library].filter(Boolean).join(' · '),
                  )
                "
              >
                {{
                  mt(recorded('huggingface', item.id) ? 'candidateRecorded' : 'recordCandidate')
                }}
              </button>
            </div>
          </article>
        </div>
        <h3 v-if="datasets.length">{{ mt('hubDatasets') }}</h3>
        <table v-if="datasets.length" class="cv-table">
          <tbody>
            <tr v-for="item in datasets" :key="item.id">
              <td><strong>{{ item.id }}</strong></td>
              <td>{{ (item.tasks ?? []).join(' · ') || '—' }}</td>
              <td>{{ mt('downloads') }} {{ compact(item.downloads) }}</td>
              <td>{{ item.license ?? '—' }}</td>
              <td class="actions">
                <button class="button small" type="button" @click="openUrl(item.url)">HF</button>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>

    <ApplicabilityView v-else-if="store.overviewSub === 'applicability'" />
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.discovery-view {
  gap: 12px;
}
.sub-switch {
  display: inline-flex;
  align-items: center;
  justify-self: start;
  gap: 3px;
  padding: 3px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.sub-switch button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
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
  box-shadow: 0 1px 2px rgb(15 23 42 / 6%);
}
.sub-count {
  color: var(--yz-faint);
  font-variant-numeric: tabular-nums;
}
.objective {
  min-width: 0;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
}
.objective summary {
  display: grid;
  gap: 7px;
  padding: 11px 12px;
  list-style: none;
  cursor: pointer;
  border-radius: inherit;
}
.objective summary::-webkit-details-marker {
  display: none;
}
.objective summary:focus-visible {
  outline: 2px solid var(--yz-accent);
  outline-offset: 2px;
}
.objective-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--yz-fs-sm);
  font-weight: 600;
}
.fold-chevron {
  flex: none;
  color: var(--yz-muted);
}
.objective[open] .fold-chevron {
  transform: rotate(180deg);
}
.objective-preview {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  color: var(--yz-muted);
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.objective[open] .objective-preview {
  display: none;
}
.objective-content {
  display: grid;
  gap: 9px;
  padding: 0 12px 12px;
}
.objective p {
  margin: 0;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.muted,
.result-meta,
small {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  margin: 0;
  padding: 4px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.fact-tile {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 3px 7px;
  min-width: 0;
  padding: 7px 8px;
  border: 0;
  border-radius: var(--yz-radius-sm);
  background: transparent;
  color: var(--yz-text);
  text-align: left;
  cursor: pointer;
}
.fact-tile:hover {
  background: var(--yz-hover);
}
.fact-tile:focus-visible {
  outline: 2px solid var(--yz-accent);
  outline-offset: 1px;
}
.fact-label {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.fact-value {
  color: var(--yz-text);
  font-size: var(--yz-fs-sm);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.panel {
  display: grid;
  gap: 9px;
  padding: 13px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
}
.panel h3 {
  margin: 0;
  color: var(--yz-text);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.next-action {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 11px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
  color: var(--yz-text);
  text-align: left;
  cursor: pointer;
  transition:
    border-color 140ms var(--yz-ease),
    background 140ms var(--yz-ease),
    transform 140ms var(--yz-ease);
}
.next-action:hover:not(:disabled) {
  border-color: var(--yz-border-strong);
  background: var(--yz-hover);
}
.next-action.primary {
  border-color: color-mix(in srgb, var(--yz-accent) 42%, var(--yz-border));
  background: var(--yz-accent-soft);
}
.action-badge {
  display: grid;
  place-items: center;
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--yz-panel);
  color: var(--yz-muted);
  transition: transform 140ms var(--yz-ease);
}
.next-action.primary .action-badge {
  color: var(--yz-accent);
}
.next-action:hover:not(:disabled) .action-badge {
  transform: translateX(2px);
}
.action-copy {
  display: grid;
  gap: 2px;
  min-width: 0;
}
.next-action:disabled {
  opacity: 0.62;
  cursor: default;
}
@container (max-width: 360px) {
  .facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.blockers {
  border-color: color-mix(in srgb, var(--yz-warning) 35%, var(--yz-border));
  background: var(--yz-warning-soft);
}
.blocker {
  display: flex;
  gap: 7px;
  align-items: flex-start;
  color: var(--yz-warning);
  font-size: var(--yz-fs-sm);
}
.blocker :deep(svg) {
  flex: none;
  margin-top: 2px;
}
.summary-links {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.summary-link {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 11px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
  color: var(--yz-text);
  font-size: var(--yz-fs-xs);
  cursor: pointer;
}
.summary-link:hover {
  background: var(--yz-hover);
}
.summary-link strong {
  color: var(--yz-accent);
}
.reference-list {
  display: grid;
  gap: 6px;
}
.reference-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: start;
  gap: 8px;
  padding: 6px 0;
}
.reference-info {
  display: grid;
  gap: 3px;
  overflow-wrap: anywhere;
}
.result-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 240px), 1fr));
  gap: 9px;
}
.result-card {
  display: grid;
  gap: 9px;
  padding: 11px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
}
.result-card header {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.result-card header strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tag-row,
.result-meta,
.card-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 9px;
}
.card-actions {
  justify-content: flex-end;
}
.search-row {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 8px;
}
.empty.small {
  padding: 10px;
}
</style>
