<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import AuthorizedImage from '../agentic/AuthorizedImage.vue'
import Icon from '../app/Icon.vue'
import { useModelops } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import { mt, mtOr } from './zh-CN'

const props = defineProps<{ datasetId: string }>()
const store = useModelops(),
  workbench = useWorkbench()
const limit = 8
const page = computed(() => store.datasetSamples[props.datasetId])
const offset = computed(() => page.value?.offset ?? 0)
const loading = ref(false)
let request: AbortController | undefined
async function load(next = offset.value) {
  request?.abort()
  const controller = new AbortController()
  request = controller
  loading.value = true
  try {
    await workbench.perform(async () => {
      try {
        await store.loadDatasetSamples(props.datasetId, next, limit, controller.signal)
      } catch (error) {
        if (!controller.signal.aborted) throw error
      }
    })
  } finally {
    if (request === controller) loading.value = false
  }
}
watch(
  () => props.datasetId,
  () => {
    void load(0)
  },
  { immediate: true },
)
onBeforeUnmount(() => request?.abort())
const end = computed(() =>
  Math.min((page.value?.offset ?? 0) + (page.value?.samples.length ?? 0), page.value?.total ?? 0),
)
</script>

<template>
  <section class="dataset-preview" data-dataset-preview>
    <header>
      <div>
        <strong>{{ mt('datasetPreview') }}</strong>
        <span v-if="page" class="status-tag">{{ mtOr(page.task_type) }}</span>
      </div>
      <span class="spacer" />
      <span v-if="page" class="range">
        {{ page.samples.length ? `${page.offset + 1}–${end}` : '0' }} / {{ page.total }}
      </span>
      <button
        type="button"
        class="agent-icon-button small"
        :aria-label="mt('previousPage')"
        :title="mt('previousPage')"
        :disabled="loading || !page || page.offset === 0"
        @click="load(Math.max(0, offset - limit))"
      >
        <Icon name="chevron_left" :size="15" />
      </button>
      <button
        type="button"
        class="agent-icon-button small"
        :aria-label="mt('nextPage')"
        :title="mt('nextPage')"
        :disabled="loading || !page || end >= page.total"
        @click="load(offset + limit)"
      >
        <Icon name="chevron_right" :size="15" />
      </button>
    </header>
    <div v-if="loading && !page" class="preview-loading"><span class="spinner" /></div>
    <div v-else-if="page" class="sample-grid">
      <article v-for="sample in page.samples" :key="sample.id" class="sample-card">
        <div class="sample-image">
          <AuthorizedImage :src="sample.preview_url" scope="modelops" :alt="sample.file" />
          <span class="sample-count"
            >{{ sample.object_count }}
            {{
              page.task_type === 'image_classification'
                ? mt('labels')
                : page.task_type === 'semantic_segmentation'
                  ? mt('regions')
                  : mt('objects')
            }}</span
          >
        </div>
        <div class="sample-meta">
          <strong :title="sample.file">{{ sample.file.split('/').at(-1) }}</strong>
          <span>{{ sample.width }} × {{ sample.height }}</span>
        </div>
        <div class="sample-labels">
          <span v-for="(count, name) in sample.class_counts" :key="name" class="status-tag"
            >{{ name }} {{ count }}</span
          >
          <span v-if="sample.group" class="group" :title="sample.group">{{ sample.group }}</span>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.dataset-preview {
  display: grid;
  gap: 10px;
  padding-top: 4px;
}
header {
  display: flex;
  align-items: center;
  gap: 6px;
}
header > div {
  display: flex;
  align-items: center;
  gap: 8px;
}
.spacer {
  flex: 1;
}
.range {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
}
.sample-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 172px), 1fr));
  gap: 10px;
}
.sample-card {
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  background: var(--yz-panel);
  box-shadow: 0 1px 2px rgb(15 23 42 / 4%);
}
.sample-image {
  position: relative;
  overflow: hidden;
  aspect-ratio: 4 / 3;
  background: var(--yz-subtle);
}
.sample-image :deep(img),
.sample-image :deep(.image-fallback) {
  width: 100%;
  height: 100%;
  object-fit: contain;
  border-radius: 0;
}
.sample-count {
  position: absolute;
  right: 7px;
  bottom: 7px;
  padding: 3px 7px;
  border-radius: 999px;
  background: rgb(20 28 26 / 78%);
  color: white;
  font-size: 11px;
  backdrop-filter: blur(4px);
}
.sample-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 9px 4px;
  font-size: var(--yz-fs-xs);
}
.sample-meta strong {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}
.sample-meta > span {
  color: var(--yz-muted);
  font-variant-numeric: tabular-nums;
}
.sample-labels {
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 30px;
  padding: 0 9px 8px;
  overflow: hidden;
}
.group {
  margin-left: auto;
  max-width: 42%;
  overflow: hidden;
  color: var(--yz-faint);
  font-family: var(--yz-mono);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.preview-loading {
  display: grid;
  place-items: center;
  min-height: 180px;
}
</style>
