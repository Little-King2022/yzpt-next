<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import YSelect from '../../ui/YSelect.vue'
import { confirmAction } from '../../app/confirm'
import { useModelops, type CvRecord } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import ImportDatasetDialog from '../dialogs/ImportDatasetDialog.vue'
import DatasetPreview from '../DatasetPreview.vue'
import { mt, mtOr } from '../zh-CN'

const store = useModelops(),
  workbench = useWorkbench()
const importing = ref(false)
const selectedDatasetId = ref('')
const splitGroups = ref<Record<string, string>>({})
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
const splitsOf = (snapshotId: string) =>
  detail.value?.splits.filter((item) => item.data.snapshot_id === snapshotId) ?? []
async function snapshot(record: CvRecord) {
  const result = await workbench.perform(() => store.createSnapshot(record.id))
  if (result) ElMessage.success(mt('snapshotCreated'))
}
async function split(record: CvRecord) {
  const result = await workbench.perform(() =>
    store.createSplit({
      snapshot_id: record.id,
      strategy: 'grouped',
      ratios: [0.7, 0.15, 0.15],
      seed: 0,
      group_key: splitGroups.value[record.id] ?? 'group',
    }),
  )
  if (result) ElMessage.success(mt('splitCreated'))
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
      <button type="button" class="button primary small" @click="importing = true">
        <Icon name="arrow_upload" :size="14" />{{ mt('importDataset') }}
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
          <div class="dataset-classes">
            <span v-for="[name, count] in classes(record)" :key="name" class="status-tag"
              >{{ name }} {{ count }}</span
            >
          </div>
        </div>
        <span class="mono updated">{{ record.updated_at.slice(0, 16).replace('T', ' ') }}</span>
        <div class="dataset-actions">
          <button type="button" class="button small" @click.stop="snapshot(record)">
            {{ mt('snapshot') }}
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
      <DatasetPreview
        v-if="selectedDatasetId"
        :key="selectedDatasetId"
        :dataset-id="selectedDatasetId"
      />
    </div>

    <template v-if="detail.snapshots.length">
      <h3>{{ mt('snapshots') }}</h3>
      <div v-for="item in detail.snapshots" :key="item.id" class="snapshot">
        <div class="snapshot-head">
          <Icon name="database" :size="15" />
          <span class="title">{{ item.name }}</span>
          <span class="status-tag">{{ item.data.image_count }} {{ mt('images') }}</span>
          <span class="status-tag">{{ item.data.group_count }} {{ mt('groups') }}</span>
          <span class="status-tag">r{{ item.data.annotation_revision ?? 1 }}</span>
          <span class="mono hash" :title="String(item.data.sha256 ?? '')"
            >{{ mt('manifestHash') }} {{ String(item.data.sha256 ?? '').slice(0, 10) }}</span
          >
          <YSelect
            v-if="Array.isArray(item.data.group_keys) && item.data.group_keys.length"
            :model-value="splitGroups[item.id] ?? 'group'"
            :options="
              ['group', ...item.data.group_keys].map((value) => ({
                value: String(value),
                label: mtOr('group_' + String(value)),
              }))
            "
            :aria-label="mt('groupBy')"
            width="104px"
            @update:model-value="splitGroups[item.id] = $event"
          />
          <button type="button" class="button small" @click="split(item)">
            {{ mt('createSplit') }}
          </button>
        </div>
        <table v-if="splitsOf(item.id).length" class="cv-table inner">
          <thead>
            <tr>
              <th>{{ mt('split') }}</th>
              <th class="num">{{ mt('train') }}</th>
              <th class="num">{{ mt('val') }}</th>
              <th class="num">{{ mt('test') }}</th>
              <th class="num">{{ mt('evaluations') }}</th>
              <th>{{ mt('testLocked') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in splitsOf(item.id)" :key="row.id">
              <td>{{ row.name }}</td>
              <td class="num">{{ counts(row).train }} / {{ groupCounts(row).train }}</td>
              <td class="num">{{ counts(row).val }} / {{ groupCounts(row).val }}</td>
              <td class="num">{{ counts(row).test }} / {{ groupCounts(row).test }}</td>
              <td class="num">{{ row.data.evaluation_count }}</td>
              <td>
                <span class="status-tag" :class="row.data.test_locked ? 'passed' : 'warning'">{{
                  row.data.test_locked ? mt('done') : mt('attention')
                }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <ImportDatasetDialog
      v-model="importing"
      :task-id="detail.task.id"
      :task-type="detail.task.task_type"
    />
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.snapshot {
  display: grid;
  gap: 6px;
  padding: 10px 0;
  border-top: 1px solid var(--yz-border);
}
.snapshot-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.snapshot-head .title {
  font-weight: 600;
}
.snapshot-head .button {
  margin-left: auto;
}
.dataset-list {
  display: grid;
  min-width: 0;
  gap: 8px;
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
.dataset-classes {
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
@container (max-width: 385px) {
  .dataset-card {
    grid-template-columns: 34px minmax(0, 1fr);
  }
  .dataset-actions {
    grid-column: 2;
    justify-content: flex-end;
  }
}
</style>
