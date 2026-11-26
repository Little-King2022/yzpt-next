<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { useModelops, type CandidateReference, type HubDataset, type HubModel, type WorkshopView } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { formatNumber, mt, mtOr, type ModelopsKey } from '../zh-CN'
import { headlineMetric } from '../metrics'

const store = useModelops(), workbench = useWorkbench()
const query = ref(''), searching = ref(false), models = ref<HubModel[]>([]), datasets = ref<HubDataset[]>([])
const detail = computed(() => store.detail)
const task = computed(() => detail.value?.task)
const scope = computed(() => [task.value?.applicability.crop, task.value?.applicability.view,
  task.value?.applicability.sensor].filter(Boolean).join(' · '))
const localModels = computed(() => {
  const released = new Map(detail.value?.releases.flatMap((record, index) =>
    record.data.action === 'register' ? [[record.data.model_id, index] as const] : []))
  return store.models.filter((item) =>
    item.task === task.value?.task_type || (task.value?.task_type === 'object_detection' && item.task.endsWith('_detection')) ||
    (task.value?.task_type === 'image_classification' && item.task.endsWith('_classification')))
    .sort((a, b) => (released.get(b.id) ?? -1) - (released.get(a.id) ?? -1))
    .slice(0, 12)
})
const references = computed(() => (task.value?.references ?? []) as CandidateReference[])
const recorded = (source: string, id: string) => references.value.some((item) => item.source === source && item.id === id)
const destination = (action: string | null | undefined) => action as WorkshopView | undefined

async function search() {
  searching.value = true
  try {
    const result = await workbench.perform(() => Promise.all([
      store.searchHubModels(query.value.trim()), store.searchHubDatasets(query.value.trim()),
    ]))
    if (result) [models.value, datasets.value] = result
  } finally { searching.value = false }
}
async function record(source: 'library' | 'huggingface', id: string, note = '') {
  if (recorded(source, id)) return
  const next = [...references.value, { source, id, note }]
  const done = await workbench.perform(async () => { await store.updateReferences(next); return true })
  if (done) ElMessage.success(mt('candidateRecorded'))
}
async function remove(source: string, id: string) {
  await workbench.perform(() => store.updateReferences(references.value.filter((item) => item.source !== source || item.id !== id)))
}
const compact = (value: number | null | undefined) => value == null ? '—' : new Intl.NumberFormat('zh-CN', { notation: 'compact' }).format(value)
const metric = (item: (typeof store.models)[number]) => {
  return headlineMetric(item.evaluation?.metrics as Record<string, number> | undefined)
}
const openUrl = (url: string) => workbench.perform(() => window.yzpt.shell.openExternal(url))
</script>

<template>
  <div v-if="detail && task" class="cv-view discovery-view">
    <section class="hero-card">
      <div class="objective">
        <span class="eyebrow">{{ mt('objective') }}</span>
        <p>{{ task.description || task.name }}</p>
        <div class="tag-row">
          <span class="status-tag">{{ mt(task.task_type as ModelopsKey) }}</span>
          <span v-for="name in task.classes" :key="name" class="status-tag">{{ name }}</span>
          <span v-if="scope" class="status-tag">{{ scope }}</span>
        </div>
      </div>
      <div class="progress-card">
        <span>{{ mt('progress') }}</span><strong>{{ detail.readiness.progress }}%</strong>
        <progress :value="detail.readiness.progress" max="100" />
        <small>{{ mtOr(detail.readiness.next_stage) }}</small>
      </div>
      <dl class="facts">
        <div><dt>{{ mt('datasets') }}</dt><dd>{{ detail.datasets.length }}</dd></div>
        <div><dt>{{ mt('snapshots') }}</dt><dd>{{ detail.snapshots.length }}</dd></div>
        <div><dt>{{ mt('training') }}</dt><dd>{{ detail.training_runs.length }}</dd></div>
        <div><dt>{{ mt('candidates') }}</dt><dd>{{ detail.candidates.length }}</dd></div>
        <div><dt>{{ mt('evaluation') }}</dt><dd>{{ detail.evaluations.length }}</dd></div>
        <div v-if="task.origin.project_name"><dt>{{ mt('sourceProject') }}</dt><dd>{{ task.origin.project_name }}</dd></div>
      </dl>
    </section>

    <section v-if="detail.readiness.actions.length || detail.readiness.blockers.length" class="readiness-grid">
      <div class="panel">
        <h3>{{ mt('nextStep') }}</h3>
        <button v-for="item in detail.readiness.actions" :key="item.code" type="button" class="next-action"
          :disabled="!item.available" @click="destination(item.action) && (store.view = destination(item.action)!)">
          <Icon :name="item.available ? 'arrow_right' : 'lock_closed'" :size="15" />
          <span><strong>{{ item.reason }}</strong><small>{{ mtOr(item.stage) }}</small></span>
        </button>
      </div>
      <div v-if="detail.readiness.blockers.length" class="panel blockers">
        <h3>{{ mt('blockers') }}</h3>
        <div v-for="item in detail.readiness.blockers" :key="item" class="blocker"><Icon name="warning" :size="15" />{{ item }}</div>
      </div>
    </section>

    <section v-if="references.length" class="panel">
      <h3>{{ mt('recordedCandidates') }}</h3>
      <div class="reference-list">
        <div v-for="item in references" :key="`${item.source}:${item.id}`" class="reference-row">
          <span class="status-tag">{{ item.source === 'library' ? mt('localModels') : 'HF' }}</span>
          <div class="reference-info">
            <strong>{{ item.id }}</strong>
            <span v-if="item.note" class="muted">{{ item.note }}</span>
          </div>
          <button type="button" class="agent-icon-button small" :title="mt('removeCandidate')" :aria-label="mt('removeCandidate')" @click="remove(item.source, item.id)"><Icon name="dismiss" :size="13" /></button>
        </div>
      </div>
    </section>

    <section class="panel">
      <h3>{{ mt('localModels') }}</h3>
      <div v-if="!localModels.length" class="empty small">{{ mt('noModels') }}</div>
      <div v-else class="result-grid">
        <article v-for="item in localModels" :key="item.id" class="result-card">
          <header><Icon name="cube" :size="16" /><strong>{{ item.name }}</strong><span class="status-tag">{{ item.family ?? item.architecture }}</span></header>
          <div class="tag-row"><span v-for="name in (item.classes ?? []).slice(0, 6)" :key="name" class="status-tag">{{ name }}</span></div>
          <div class="result-meta"><span>{{ mt('inputSize') }} {{ (item.input_size ?? []).join('×') || '—' }}</span><span>{{ metric(item) == null ? mt('unverified') : `mAP50 / Top-1 ${formatNumber(metric(item))}` }}</span></div>
          <button type="button" class="button small" :disabled="recorded('library', item.id)" @click="record('library', item.id, item.source ?? '')">{{ mt(recorded('library', item.id) ? 'candidateRecorded' : 'recordCandidate') }}</button>
        </article>
      </div>
    </section>

    <section class="panel hub-search">
      <h3>{{ mt('hubModels') }} / {{ mt('hubDatasets') }}</h3>
      <form class="search-row" @submit.prevent="search"><el-input v-model="query" :placeholder="mt('searchKeyword')" clearable /><button type="submit" class="button primary small" :disabled="searching"><Icon name="search" :size="14" />{{ mt('search') }}</button></form>
      <div v-if="models.length" class="result-grid">
        <article v-for="item in models" :key="item.id" class="result-card">
          <header><Icon name="brain_circuit" :size="16" /><strong>{{ item.id }}</strong></header>
          <div class="tag-row"><span class="status-tag">{{ item.task ?? '—' }}</span><span v-if="item.library" class="status-tag">{{ item.library }}</span><span class="status-tag" :class="item.gated ? 'warning' : ''">{{ item.gated ? mt('gated') : mt('public') }}</span></div>
          <div class="result-meta"><span>{{ mt('downloads') }} {{ compact(item.downloads) }}</span><span>{{ mt('likes') }} {{ compact(item.likes) }}</span><span>{{ mt('license') }} {{ item.license ?? '—' }}</span></div>
          <div class="card-actions"><button class="button small" type="button" @click="openUrl(item.url)">HF</button><button class="button small" type="button" :disabled="recorded('huggingface', item.id)" @click="record('huggingface', item.id, [item.task, item.library].filter(Boolean).join(' · '))">{{ mt(recorded('huggingface', item.id) ? 'candidateRecorded' : 'recordCandidate') }}</button></div>
        </article>
      </div>
      <h3 v-if="datasets.length">{{ mt('hubDatasets') }}</h3>
      <table v-if="datasets.length" class="cv-table"><tbody><tr v-for="item in datasets" :key="item.id"><td><strong>{{ item.id }}</strong></td><td>{{ (item.tasks ?? []).join(' · ') || '—' }}</td><td>{{ mt('downloads') }} {{ compact(item.downloads) }}</td><td>{{ item.license ?? '—' }}</td><td class="actions"><button class="button small" type="button" @click="openUrl(item.url)">HF</button></td></tr></tbody></table>
    </section>
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.discovery-view { gap: 14px; }
.hero-card {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(92px, 24%);
  align-items: start;
  gap: 14px;
  padding: 16px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
}
.objective { display: grid; gap: 7px; min-width: 0; }
.objective p { margin: 0; line-height: 1.65; overflow-wrap: anywhere; }
.eyebrow,.muted,.result-meta,small { color: var(--yz-muted); font-size: var(--yz-fs-xs); }
.eyebrow { font-weight: 600; }
.progress-card { display: grid; gap: 5px; align-content: start; }
.progress-card strong { font-size: 28px; font-variant-numeric: tabular-nums; }
.progress-card progress { width: 100%; height: 6px; accent-color: var(--yz-accent); }
.facts {
  display: flex;
  grid-column: 1 / -1;
  flex-wrap: wrap;
  gap: 10px;
  margin: 0;
  padding-top: 12px;
  border-top: 1px solid var(--yz-border);
}
.facts > div { display: grid; flex: 1 1 56px; gap: 4px; min-width: 0; }
.facts dt { color: var(--yz-muted); font-size: var(--yz-fs-xs); }
.facts dd { margin: 0; font-weight: 600; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.panel { display: grid; gap: 10px; padding: 14px; border: 1px solid var(--yz-border); border-radius: var(--yz-radius-lg); background: var(--yz-panel); }.panel h3 { margin: 0; color: var(--yz-text); }
.readiness-grid { display: grid; grid-template-columns: 2fr 1fr; gap: 12px; }.next-action { display: flex; align-items: center; gap: 9px; padding: 8px 10px; border: 0; border-radius: var(--yz-radius); background: var(--yz-hover); color: var(--yz-text); text-align: left; cursor: pointer; }.next-action span { display: grid; gap: 2px; }.next-action:disabled { opacity: .55; cursor: default; }.blocker { display: flex; gap: 7px; align-items: center; color: var(--yz-warning); font-size: var(--yz-fs-sm); }
.reference-list { display: grid; gap: 6px; }
.reference-row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: start; gap: 8px; padding: 6px 0; }
.reference-info { display: grid; gap: 3px; overflow-wrap: anywhere; }
.result-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 260px), 1fr)); gap: 9px; }.result-card { display: grid; gap: 9px; padding: 11px; border: 1px solid var(--yz-border); border-radius: var(--yz-radius); }.result-card header { display: flex; align-items: center; gap: 6px; min-width: 0; }.result-card header strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.tag-row,.result-meta,.card-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 9px; }.card-actions { justify-content: flex-end; }
.search-row { display: grid; grid-template-columns: 1fr auto; gap: 8px; }.empty.small { padding: 10px; }
@container (max-width: 470px) { .readiness-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
