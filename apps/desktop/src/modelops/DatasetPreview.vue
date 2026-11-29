<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import AuthorizedImage from '../agentic/AuthorizedImage.vue'
import Icon from '../app/Icon.vue'
import { useModelops } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import SampleLightbox from './SampleLightbox.vue'
import { mt, mtOr } from './zh-CN'

const props = defineProps<{ datasetId: string }>()
const store = useModelops(),
  workbench = useWorkbench()
const pageSize = ref(4)
const overlay = ref(true)
const page = computed(() => store.datasetSamples[props.datasetId])
const offset = computed(() => page.value?.offset ?? 0)
const loading = ref(false)
const collapsed = ref(false)
const activeIndex = ref<number | null>(null)
const lightboxOpen = computed({
  get: () => activeIndex.value !== null,
  set: (value: boolean) => {
    if (!value) activeIndex.value = null
  },
})

let request: AbortController | undefined
async function load(next = offset.value) {
  request?.abort()
  const controller = new AbortController()
  request = controller
  loading.value = true
  try {
    await workbench.perform(async () => {
      try {
        await store.loadDatasetSamples(props.datasetId, next, pageSize.value, controller.signal)
      } catch (error) {
        if (!controller.signal.aborted) throw error
      }
    })
  } finally {
    if (request === controller) loading.value = false
  }
}

watch(
  () => [props.datasetId, pageSize.value],
  ([id], prev) => {
    if (id !== prev?.[0]) activeIndex.value = null
    void load(0)
  },
  { immediate: true },
)
onBeforeUnmount(() => request?.abort())

const end = computed(() =>
  Math.min((page.value?.offset ?? 0) + (page.value?.samples.length ?? 0), page.value?.total ?? 0),
)
const totalPages = computed(() =>
  Math.max(1, Math.ceil((page.value?.total ?? 0) / pageSize.value)),
)
const currentPage = computed(() => Math.floor(offset.value / pageSize.value) + 1)
const unitLabel = computed(() =>
  page.value?.task_type === 'image_classification'
    ? mt('labels')
    : page.value?.task_type === 'semantic_segmentation'
      ? mt('regions')
      : mt('objects'),
)

function previewUrl(url: string) {
  const separator = url.includes('?') ? '&' : '?'
  return `${url}${separator}overlay=${overlay.value}`
}

async function turnPageFromLightbox(delta: number) {
  if (!page.value || loading.value) return
  const targetOffset =
    delta < 0
      ? Math.max(0, offset.value - pageSize.value)
      : Math.min(Math.max(0, page.value.total - 1), offset.value + pageSize.value)
  await load(targetOffset)
  const count = page.value?.samples.length ?? 0
  if (count > 0) activeIndex.value = delta < 0 ? count - 1 : 0
}
</script>

<template>
  <section class="dataset-preview" data-dataset-preview>
    <header>
      <div class="title-group">
        <strong>{{ mt('datasetPreview') }}</strong>
        <span v-if="page" class="status-tag">{{ mtOr(page.task_type) }}</span>
      </div>
      <span class="spacer" />
      <button
        type="button"
        class="button small"
        :class="{ active: overlay }"
        :aria-pressed="overlay"
        @click="overlay = !overlay"
      >
        <Icon :name="overlay ? 'eye' : 'eye_off'" :size="14" />
        <span>{{ mt(overlay ? 'showOverlay' : 'originalImage') }}</span>
      </button>
      <div class="size-pills" :aria-label="mt('perPage')">
        <button
          v-for="size in [4, 8, 12]"
          :key="size"
          type="button"
          :class="{ active: pageSize === size }"
          @click="pageSize = size"
        >
          {{ size }}
        </button>
      </div>
      <span v-if="page" class="range">
        {{ currentPage }} / {{ totalPages }} ·
        {{ page.samples.length ? `${page.offset + 1}–${end}` : '0' }} / {{ page.total }}
      </span>
      <button
        type="button"
        class="agent-icon-button small"
        :aria-label="mt('previousPage')"
        :title="mt('previousPage')"
        :disabled="loading || !page || page.offset === 0"
        @click="load(Math.max(0, offset - pageSize))"
      >
        <Icon name="chevron_left" :size="15" />
      </button>
      <button
        type="button"
        class="agent-icon-button small"
        :aria-label="mt('nextPage')"
        :title="mt('nextPage')"
        :disabled="loading || !page || end >= page.total"
        @click="load(offset + pageSize)"
      >
        <Icon name="chevron_right" :size="15" />
      </button>
      <button type="button" class="button small" @click="collapsed = !collapsed">
        {{ mt(collapsed ? 'showSamples' : 'hideSamples') }}
      </button>
    </header>

    <div v-if="!collapsed && loading && !page" class="preview-loading"><span class="spinner" /></div>
    <div v-else-if="!collapsed && page" class="sample-grid">
      <article
        v-for="(sample, index) in page.samples"
        :key="sample.id"
        class="sample-card"
        tabindex="0"
        @click="activeIndex = index"
        @keydown.enter="activeIndex = index"
      >
        <div class="sample-image">
          <AuthorizedImage :src="previewUrl(sample.preview_url)" scope="modelops" :alt="sample.file" />
          <span class="sample-zoom" :title="mt('viewDetail')"><Icon name="zoom_in" :size="14" /></span>
          <span class="sample-count">{{ sample.object_count }} {{ unitLabel }}</span>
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

    <SampleLightbox
      v-if="page"
      v-model="lightboxOpen"
      :samples="page.samples"
      :index="activeIndex ?? 0"
      :total="page.total"
      :offset="page.offset"
      :dataset-id="props.datasetId"
      :task-type="page.task_type"
      :loading-page="loading"
      @update:index="(value: number) => (activeIndex = value)"
      @request-page="turnPageFromLightbox"
      @annotate="(imageId: string) => store.openAnnotationImage(props.datasetId, imageId)"
    />
  </section>
</template>

<style scoped>
.dataset-preview {
  display: grid;
  gap: 12px;
  padding-top: 6px;
}
header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.title-group {
  display: flex;
  align-items: center;
  gap: 8px;
}
.spacer {
  flex: 1;
}
.button.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.size-pills {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--yz-border);
  border-radius: 7px;
  background: var(--yz-subtle);
}
.size-pills button {
  height: 24px;
  min-width: 26px;
  padding: 0 6px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
  cursor: pointer;
}
.size-pills button.active {
  background: var(--yz-panel);
  color: var(--yz-text);
  font-weight: 600;
  box-shadow: var(--yz-shadow-sm);
}
.range {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
}
.sample-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 172px), 1fr));
  gap: 12px;
}
.sample-card {
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--yz-border);
  border-radius: 11px;
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
  cursor: pointer;
  transition:
    border-color 140ms var(--yz-ease),
    transform 140ms var(--yz-ease),
    box-shadow 140ms var(--yz-ease);
}
.sample-card:hover {
  border-color: color-mix(in srgb, var(--yz-accent) 45%, var(--yz-border));
  box-shadow: var(--yz-shadow);
  transform: translateY(-1px);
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
  transition: transform 220ms var(--yz-ease);
}
.sample-card:hover .sample-image :deep(img) {
  transform: scale(1.03);
}
.sample-zoom {
  position: absolute;
  top: 7px;
  right: 7px;
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: rgb(20 28 26 / 68%);
  color: #fff;
  opacity: 0;
  backdrop-filter: blur(4px);
  transition: opacity 140ms var(--yz-ease);
}
.sample-card:hover .sample-zoom,
.sample-card:focus-visible .sample-zoom {
  opacity: 1;
}
.sample-count {
  position: absolute;
  right: 7px;
  bottom: 7px;
  padding: 3px 8px;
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
  padding: 9px 10px 4px;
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
  padding: 0 10px 9px;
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
