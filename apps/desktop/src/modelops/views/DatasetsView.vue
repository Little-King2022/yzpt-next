<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { confirmAction } from '../../app/confirm'
import { useModelops, type CvRecord } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import ImportDatasetDialog from '../dialogs/ImportDatasetDialog.vue'
import SplitDialog from '../dialogs/SplitDialog.vue'
import TrainDialog from '../dialogs/TrainDialog.vue'
import DatasetPreview from '../DatasetPreview.vue'
import { mt, mtOr } from '../zh-CN'

const props = defineProps<{ agentic?: boolean }>()
const store = useModelops(),
  workbench = useWorkbench()
const importing = ref(false)
const selectedDatasetId = ref('')
const splitTarget = ref<{ dataset?: CvRecord; snapshot?: CvRecord } | null>(null)
const trainOpen = ref(false)
const trainSplitId = ref('')

const detail = computed(() =>
  store.detail?.task.id === store.selectedTaskId ? store.detail : null,
)
watch(
  () => detail.value?.datasets.map((item) => item.id) ?? [],
  (ids) => {
    if (!ids.includes(selectedDatasetId.value)) selectedDatasetId.value = ids.at(-1) ?? ''
  },
  { immediate: true },
)
const imports = computed(() =>
  store.jobs.filter(
    (job) =>
      (job.params as Record<string, unknown>)?.op === 'import_dataset' &&
      (job.params as Record<string, unknown>)?.task_id === store.selectedTaskId &&
      ['queued', 'running', 'failed'].includes(job.state),
  ),
)
const classes = (record: CvRecord) =>
  Object.entries((record.data.class_counts ?? {}) as Record<string, number>)
const snapshotsFor = (datasetId: string) =>
  detail.value?.snapshots.filter((item) => item.data.dataset_id === datasetId) ?? []
const splitsOf = (snapshotId: string) =>
  detail.value?.splits.filter((item) => item.data.snapshot_id === snapshotId) ?? []
const splitsForDataset = (datasetId: string) =>
  snapshotsFor(datasetId).flatMap((snap) => splitsOf(snap.id))
const selectedSplits = computed(() =>
  selectedDatasetId.value ? splitsForDataset(selectedDatasetId.value) : [],
)
const needsAnnotation = (record: CvRecord) =>
  Number(record.data.object_count ?? 0) === 0 || Number(record.data.pending_count ?? 0) > 0

async function snapshot(record: CvRecord) {
  const result = await workbench.perform(() => store.createSnapshot(record.id))
  if (result) ElMessage.success(mt('snapshotCreated'))
}
function openTrain(splitId: string) {
  trainSplitId.value = splitId
  trainOpen.value = true
}
async function remove(record: CvRecord) {
  try {
    await confirmAction(`${mt('deleteDataset')}「${record.name}」？`, '', {
      confirmButtonText: mt('remove'),
      cancelButtonText: mt('cancel'),
      type: 'warning',
      danger: true,
    })
  } catch {
    return
  }
  const done = await workbench.perform(async () => {
    await store.deleteDataset(record.id)
    return true
  })
  if (done) ElMessage.success(`${mt('datasetDeleted')}：${record.name}`)
}
const counts = (record: CvRecord) => (record.data.counts ?? {}) as Record<string, number>
const groupCounts = (record: CvRecord) => (record.data.group_counts ?? {}) as Record<string, number>
const annotationUnit = (record: CvRecord) =>
  record.data.task_type === 'semantic_segmentation'
    ? mt('regions')
    : record.data.task_type === 'image_classification'
      ? mt('labels')
      : mt('objects')
</script>

<template>
  <div v-if="detail" class="cv-view">
    <div class="toolbar">
      <button type="button" class="button primary" @click="importing = true">
        <Icon name="arrow_upload" :size="16" />{{ mt('importDataset') }}
      </button>
    </div>
    <div v-for="job in imports" :key="job.id" class="job-line" :class="job.state">
      <span class="status-tag" :class="job.state">{{ job.message }}</span>
      <span class="title">{{ job.title }}</span>
      <progress v-if="job.state !== 'failed'" :value="job.progress" max="1" />
      <button
        v-if="job.state !== 'failed'"
        type="button"
        class="button small"
        @click="workbench.perform(() => store.cancelJob(job.id))"
      >
        {{ mt('cancel') }}
      </button>
    </div>
    <div v-if="!detail.datasets.length && !imports.length" class="empty">
      <Icon name="image_multiple" :size="26" />
      <span>{{ mt('noDatasets') }}</span>
    </div>
    <div v-else-if="detail.datasets.length" class="dataset-list">
      <article
        v-for="record in [...detail.datasets].reverse()"
        :key="record.id"
        class="dataset-card"
        :class="{ selected: record.id === selectedDatasetId }"
        @click="selectedDatasetId = record.id"
      >
        <div class="dataset-icon"><Icon name="image_multiple" :size="20" /></div>
        <div class="dataset-main">
          <div class="dataset-title">
            <strong>{{ record.name }}</strong>
            <span class="status-tag">{{ mtOr(String(record.data.format ?? '')) }}</span>
            <span class="status-tag">{{ mtOr(String(record.data.task_type ?? '')) }}</span>
          </div>
          <div class="dataset-stats">
            <span
              ><b>{{ record.data.image_count }}</b
              >{{ mt('images') }}</span
            >
            <span
              ><b>{{ record.data.object_count }}</b
              >{{ annotationUnit(record) }}</span
            >
            <span
              ><b>{{ record.data.group_count }}</b
              >{{ mt('groups') }}</span
            >
            <span>{{ ((record.data.source_splits ?? []) as string[]).join(' / ') || '—' }}</span>
          </div>
          <div class="dataset-pipeline">
            <span class="step-pill done">{{ mt('stepImported') }}</span>
            <span class="step-sep">›</span>
            <span class="step-pill" :class="{ done: snapshotsFor(record.id).length > 0 }">
              {{ snapshotsFor(record.id).length ? mt('stepFrozen') : mt('stepUnfrozen') }}
            </span>
            <span class="step-sep">›</span>
            <span class="step-pill" :class="{ done: splitsForDataset(record.id).length > 0 }">
              {{ splitsForDataset(record.id).length ? mt('stepSplit') : mt('stepUnsplit') }}
            </span>
            <span v-for="[name, count] in classes(record)" :key="name" class="status-tag"
              >{{ name }} {{ count }}</span
            >
          </div>
        </div>
        <span class="mono updated">{{ record.updated_at.slice(0, 16).replace('T', ' ') }}</span>
        <div class="dataset-actions">
          <button
            v-if="needsAnnotation(record)"
            type="button"
            class="button primary small"
            @click.stop="store.openView('annotations')"
          >
            {{ mt('goToAnnotation') }}
          </button>
          <template v-else-if="splitsForDataset(record.id).length">
            <button
              type="button"
              class="button primary small"
              :disabled="store.runtime?.state !== 'installed'"
              @click.stop="openTrain(splitsForDataset(record.id).at(-1)!.id)"
            >
              {{ mt('startTraining') }}
            </button>
            <button
              type="button"
              class="button small"
              @click.stop="splitTarget = { dataset: record }"
            >
              {{ mt('newSplit') }}
            </button>
          </template>
          <button
            v-else
            type="button"
            class="button primary small"
            @click.stop="splitTarget = { dataset: record }"
          >
            {{ mt('prepareSplit') }}
          </button>
          <button
            type="button"
            class="agent-icon-button small"
            :aria-label="`${mt('deleteDataset')} ${record.name}`"
            :title="mt('deleteDataset')"
            @click.stop="remove(record)"
          >
            <Icon name="delete" :size="13" />
          </button>
        </div>
      </article>

      <section v-if="selectedSplits.length" class="splits-panel">
        <div class="panel-head">
          <h3>{{ mt('splits') }}</h3>
          <button
            v-if="selectedDatasetId"
            type="button"
            class="button small"
            @click="
              splitTarget = {
                dataset: detail.datasets.find((item) => item.id === selectedDatasetId),
              }
            "
          >
            {{ mt('newSplit') }}
          </button>
        </div>
        <div class="scroll-table">
          <table class="cv-table">
            <thead>
              <tr>
                <th>{{ mt('split') }}</th>
                <th class="num">{{ mt('train') }}</th>
                <th class="num">{{ mt('val') }}</th>
                <th class="num">{{ mt('test') }}</th>
                <th>{{ mt('testLocked') }}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in [...selectedSplits].reverse()" :key="row.id">
                <td>{{ row.name }}</td>
                <td class="num">{{ counts(row).train }} / {{ groupCounts(row).train }}</td>
                <td class="num">{{ counts(row).val }} / {{ groupCounts(row).val }}</td>
                <td class="num">{{ counts(row).test }} / {{ groupCounts(row).test }}</td>
                <td>
                  <span class="status-tag" :class="row.data.test_locked ? 'passed' : 'warning'">{{
                    row.data.test_locked ? mt('done') : mt('attention')
                  }}</span>
                </td>
                <td class="actions">
                  <button
                    type="button"
                    class="button small"
                    :disabled="store.runtime?.state !== 'installed'"
                    @click="openTrain(row.id)"
                  >
                    {{ mt('startTraining') }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <DatasetPreview
        v-if="selectedDatasetId"
        :key="selectedDatasetId"
        :dataset-id="selectedDatasetId"
      />
    </div>

    <details v-if="detail.snapshots.length" class="snapshot-details">
      <summary>{{ mt('snapshotHistory') }}（{{ detail.snapshots.length }}）</summary>
      <div v-for="item in [...detail.snapshots].reverse()" :key="item.id" class="snapshot">
        <div class="snapshot-head">
          <Icon name="database" :size="15" />
          <span class="title">{{ item.name }}</span>
          <span class="status-tag">{{ item.data.image_count }} {{ mt('images') }}</span>
          <span class="status-tag">{{ item.data.group_count }} {{ mt('groups') }}</span>
          <span class="status-tag">r{{ item.data.annotation_revision ?? 1 }}</span>
          <span class="mono hash" :title="String(item.data.sha256 ?? '')"
            >{{ mt('manifestHash') }} {{ String(item.data.sha256 ?? '').slice(0, 10) }}</span
          >
          <button type="button" class="button small" @click="splitTarget = { snapshot: item }">
            {{ mt('createSplit') }}
          </button>
        </div>
      </div>
      <div
        v-if="selectedDatasetId"
        class="snapshot-extra"
      >
        <button
          type="button"
          class="button small"
          @click="
            snapshot(detail.datasets.find((item) => item.id === selectedDatasetId)!)
          "
        >
          {{ mt('snapshot') }}
        </button>
      </div>
    </details>
    <ImportDatasetDialog
      v-model="importing"
      :task-id="detail.task.id"
      :task-type="detail.task.task_type"
    />
    <SplitDialog
      :model-value="!!splitTarget"
      :dataset="splitTarget?.dataset"
      :snapshot="splitTarget?.snapshot"
      :agentic="props.agentic"
      @update:model-value="(val: boolean) => !val && (splitTarget = null)"
    />
    <TrainDialog v-model="trainOpen" :splits="detail.splits" :split-id="trainSplitId" />
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.splits-panel {
  display: grid;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  background: var(--yz-panel);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.panel-head h3 {
  margin: 0;
  color: var(--yz-text);
}
.snapshot-details {
  border-top: 1px solid var(--yz-border);
  padding-top: 8px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.snapshot-details summary {
  cursor: pointer;
  margin-bottom: 6px;
}
.snapshot {
  display: grid;
  gap: 6px;
  padding: 8px 0;
  border-top: 1px solid var(--yz-border);
}
.snapshot-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.snapshot-head .title {
  font-weight: 600;
  color: var(--yz-text);
}
.snapshot-head .button {
  margin-left: auto;
}
.snapshot-extra {
  padding-top: 6px;
}
.dataset-list {
  display: grid;
  min-width: 0;
  gap: 10px;
  container-type: inline-size;
}
.dataset-card {
  display: grid;
  grid-template-columns: 38px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  background: var(--yz-bg);
  cursor: pointer;
  transition:
    border-color 0.15s ease,
    box-shadow 0.15s ease;
}
.dataset-card:hover {
  border-color: var(--yz-border-strong);
  box-shadow: 0 4px 14px rgb(15 23 42 / 6%);
}
.dataset-card.selected {
  border-color: color-mix(in srgb, var(--yz-accent) 55%, var(--yz-border));
  box-shadow: 0 0 0 2px var(--yz-accent-soft);
}
.dataset-icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 9px;
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.dataset-main {
  display: grid;
  gap: 5px;
  min-width: 0;
}
.dataset-title,
.dataset-stats,
.dataset-pipeline {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
}
.dataset-title strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dataset-stats {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.dataset-stats span {
  display: inline-flex;
  gap: 3px;
}
.dataset-stats b {
  color: var(--yz-text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.step-pill {
  padding: 1px 6px;
  border-radius: 999px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
  background: var(--yz-subtle);
}
.step-pill.done {
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
}
.step-sep {
  color: var(--yz-faint);
  font-size: var(--yz-fs-xs);
}
.updated {
  color: var(--yz-faint);
  white-space: nowrap;
}
.dataset-actions {
  display: flex;
  align-items: center;
  gap: 5px;
}
@container (max-width: 560px) {
  .dataset-card {
    grid-template-columns: 38px minmax(0, 1fr) auto;
  }
  .updated {
    display: none;
  }
}
@container (max-width: 420px) {
  .dataset-card {
    grid-template-columns: 34px minmax(0, 1fr);
  }
  .dataset-actions {
    grid-column: 2;
    justify-content: flex-end;
  }
}
</style>
