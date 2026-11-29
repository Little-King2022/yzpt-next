<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api } from '../api/client'
import AuthorizedImage from '../agentic/AuthorizedImage.vue'
import { preloadAuthorizedImage } from '../agentic/imageCache'
import Icon from '../app/Icon.vue'
import YDialog from '../ui/YDialog.vue'
import { formatNumber, mt } from './zh-CN'

type EffectPreviewSet = components['schemas']['EffectPreviewSet']
type EffectPreviewSample = components['schemas']['EffectPreviewSample']
type LayerMode = 'prediction' | 'truth' | 'raw'

const PAGE_SIZE = 4

const props = defineProps<{
  kind: 'training' | 'evaluation'
  targetId: string
  refreshKey?: string | number
}>()

const data = ref<EffectPreviewSet | null>(null)
const mode = ref<LayerMode>('prediction')
const offset = ref(0)
const loading = ref(false)
const showInitialSkeleton = ref(false)
const activeIndex = ref<number | null>(null)
let controller: AbortController | undefined
let skeletonTimer: ReturnType<typeof setTimeout> | undefined
let preloadTimer: ReturnType<typeof setTimeout> | undefined

const dialogOpen = computed({
  get: () => activeIndex.value !== null,
  set: (open: boolean) => {
    if (!open) activeIndex.value = null
  },
})

const samples = computed(() => data.value?.samples ?? [])
const total = computed(() => data.value?.total ?? samples.value.length)
const canSwitch = computed(() => total.value > samples.value.length && samples.value.length > 0)
const activeSample = computed(() =>
  activeIndex.value !== null ? (samples.value[activeIndex.value] ?? null) : null,
)
const isClassification = computed(() => data.value?.task_type === 'image_classification')

const rangeLabel = computed(() => {
  if (!samples.value.length || total.value <= samples.value.length) return ''
  const start = (data.value?.offset ?? offset.value) + 1
  const end = start + samples.value.length - 1
  return end <= total.value ? `${start}–${end} / ${total.value}` : `${start}–${end % total.value} / ${total.value}`
})

function imageUrl(sample: EffectPreviewSample, layer: LayerMode, full = false): string {
  const effective = isClassification.value ? 'raw' : layer
  const stamp = `${data.value?.source ?? ''}-${data.value?.epoch ?? 0}`
  return `${sample.preview_url}?mode=${effective}&full=${full}&v=${stamp}`
}

function scheduleWarmThumbnails() {
  clearTimeout(preloadTimer)
  preloadTimer = setTimeout(() => {
    if (isClassification.value) return
    const alternates: LayerMode[] = (['prediction', 'truth', 'raw'] as const).filter(
      (item) => item !== mode.value,
    )
    for (const sample of samples.value) {
      for (const alt of alternates) {
        preloadAuthorizedImage(imageUrl(sample, alt, false), 'modelops')
      }
    }
  }, 60)
}

function warmComparisonPair(sample: EffectPreviewSample | undefined) {
  if (!sample) return
  if (isClassification.value) {
    preloadAuthorizedImage(imageUrl(sample, 'raw', true), 'modelops')
    return
  }
  preloadAuthorizedImage(imageUrl(sample, 'truth', true), 'modelops')
  preloadAuthorizedImage(imageUrl(sample, 'prediction', true), 'modelops')
}

async function fetchPreviews(nextOffset = offset.value) {
  if (!props.targetId) return
  controller?.abort()
  clearTimeout(skeletonTimer)
  const current = new AbortController()
  controller = current
  loading.value = true
  if (!samples.value.length) {
    skeletonTimer = setTimeout(() => {
      if (loading.value && !samples.value.length) showInitialSkeleton.value = true
    }, 140)
  }
  try {
    const query = { offset: nextOffset, limit: PAGE_SIZE }
    const response =
      props.kind === 'training'
        ? await api().GET('/api/v1/cv/training/{training_run_id}/previews', {
            params: { path: { training_run_id: props.targetId }, query },
            signal: current.signal,
          })
        : await api().GET('/api/v1/cv/evaluations/{evaluation_id}/previews', {
            params: { path: { evaluation_id: props.targetId }, query },
            signal: current.signal,
          })
    if (!current.signal.aborted && response.data) {
      const nextSamples = response.data.samples ?? []
      data.value = response.data
      offset.value = response.data.offset ?? nextOffset
      if (activeIndex.value !== null && activeIndex.value >= nextSamples.length) {
        activeIndex.value = nextSamples.length ? 0 : null
      }
      scheduleWarmThumbnails()
      if (activeSample.value) warmComparisonPair(activeSample.value)
    }
  } catch {
    // Optional live preview; silently degrade if unavailable.
  } finally {
    if (controller === current) {
      clearTimeout(skeletonTimer)
      loading.value = false
      showInitialSkeleton.value = false
    }
  }
}

function nextSampleBatch() {
  if (loading.value || !canSwitch.value) return
  const next = (offset.value + PAGE_SIZE) % Math.max(1, total.value)
  void fetchPreviews(next)
}

watch(
  () => [props.kind, props.targetId, props.refreshKey] as const,
  ([nextKind, nextId], prev) => {
    const targetChanged = nextKind !== prev?.[0] || nextId !== prev?.[1]
    if (targetChanged) {
      data.value = null
      offset.value = 0
      activeIndex.value = null
      showInitialSkeleton.value = false
    }
    void fetchPreviews(targetChanged ? 0 : offset.value)
  },
  { immediate: true },
)

watch(activeIndex, (idx) => {
  if (idx === null || !samples.value.length) return
  warmComparisonPair(samples.value[idx])
  if (samples.value.length > 1) {
    warmComparisonPair(samples.value[(idx + 1) % samples.value.length])
    warmComparisonPair(samples.value[(idx - 1 + samples.value.length) % samples.value.length])
  }
})

onBeforeUnmount(() => {
  controller?.abort()
  clearTimeout(skeletonTimer)
  clearTimeout(preloadTimer)
})

function sampleMetricLine(sample: EffectPreviewSample): string {
  if (typeof sample.iou === 'number') {
    const cov =
      typeof sample.truth_coverage === 'number' && typeof sample.predicted_coverage === 'number'
        ? ` · ${formatNumber(sample.truth_coverage, 1)}% → ${formatNumber(sample.predicted_coverage, 1)}%`
        : ''
    return `IoU ${formatNumber(sample.iou, 3)}${cov}`
  }
  if (typeof sample.predicted_count === 'number') {
    return typeof sample.truth_count === 'number'
      ? `${mt('truth')} ${sample.truth_count} · ${mt('predicted')} ${sample.predicted_count}`
      : `${mt('predicted')} ${sample.predicted_count}`
  }
  if (sample.predicted_label) {
    const conf =
      typeof sample.confidence === 'number' ? ` (${Math.round(sample.confidence * 100)}%)` : ''
    return sample.truth_label
      ? `${sample.truth_label} → ${sample.predicted_label}${conf}`
      : `${sample.predicted_label}${conf}`
  }
  return sample.group || sample.file
}

function stepSample(delta: number) {
  if (activeIndex.value === null || !samples.value.length) return
  activeIndex.value = (activeIndex.value + delta + samples.value.length) % samples.value.length
}
</script>

<template>
  <section
    v-if="samples.length || showInitialSkeleton"
    class="cv-preview-strip"
    data-testid="cv-effect-previews"
  >
    <div class="strip-head">
      <span class="strip-title">{{ mt(kind === 'training' ? 'valPreview' : 'testPreview') }}</span>
      <span v-if="data?.epoch && data.source === 'live'" class="status-tag">
        {{ data.epoch }} {{ mt('epoch') }} · {{ mt('bestWeights') }}
      </span>
      <span v-else-if="data?.source === 'onnx'" class="status-tag">{{ mt('onnxCandidate') }}</span>
      <span v-if="loading" class="loading-chip" role="status">
        <span class="spinner small" />
        <span v-if="!samples.length">{{ mt('loadingPreviews') }}</span>
      </span>
      <span class="spacer" />
      <span v-if="rangeLabel" class="range-readout">{{ rangeLabel }}</span>
      <button
        v-if="canSwitch"
        type="button"
        class="switch-btn"
        :disabled="loading"
        @click="nextSampleBatch"
      >
        <Icon name="arrow_sync" :size="12" :class="{ spinning: loading }" />
        <span>{{ mt('switchSamples') }}</span>
      </button>
      <div v-if="samples.length && !isClassification" class="mode-pills" role="group">
        <button
          type="button"
          :class="{ active: mode === 'prediction' }"
          @click="mode = 'prediction'"
        >
          {{ mt('predictionLayer') }}
        </button>
        <button type="button" :class="{ active: mode === 'truth' }" @click="mode = 'truth'">
          {{ mt('showOverlay') }}
        </button>
        <button type="button" :class="{ active: mode === 'raw' }" @click="mode = 'raw'">
          {{ mt('originalImage') }}
        </button>
      </div>
    </div>

    <div v-if="!samples.length && showInitialSkeleton" class="thumb-grid" aria-busy="true">
      <div v-for="placeholder in PAGE_SIZE" :key="placeholder" class="thumb-skeleton">
        <div class="skeleton-media"><span class="spinner small" /></div>
        <div class="skeleton-caption" />
      </div>
    </div>

    <div v-else class="thumb-grid" :class="{ 'is-switching': loading }">
      <button
        v-for="(sample, idx) in samples"
        :key="sample.image_id"
        type="button"
        class="thumb-card"
        @pointerenter="warmComparisonPair(sample)"
        @focus="warmComparisonPair(sample)"
        @click="activeIndex = idx"
      >
        <div class="thumb-media">
          <AuthorizedImage :src="imageUrl(sample, mode)" scope="modelops" :alt="sample.file" />
          <span v-if="sample.kind === 'failure'" class="thumb-flag">{{ mt('failureSample') }}</span>
          <span class="thumb-zoom" :title="mt('viewDetail')">
            <Icon name="zoom_in" :size="13" />
          </span>
        </div>
        <div class="thumb-caption">
          <span class="thumb-metric">{{ sampleMetricLine(sample) }}</span>
        </div>
      </button>
    </div>

    <YDialog
      v-model:open="dialogOpen"
      :title="activeSample?.file || mt('viewDetail')"
      width="880px"
    >
      <div v-if="activeSample" class="compare-dialog">
        <div v-if="isClassification" class="compare-single">
          <AuthorizedImage
            :src="imageUrl(activeSample, 'raw', true)"
            scope="modelops"
            :alt="activeSample.file"
          />
        </div>
        <div v-else class="compare-pair">
          <figure>
            <figcaption>{{ mt('showOverlay') }}</figcaption>
            <div class="compare-frame">
              <AuthorizedImage
                :src="imageUrl(activeSample, 'truth', true)"
                scope="modelops"
                :alt="activeSample.file"
              />
            </div>
          </figure>
          <figure>
            <figcaption>{{ mt('predictionLayer') }}</figcaption>
            <div class="compare-frame">
              <AuthorizedImage
                :src="imageUrl(activeSample, 'prediction', true)"
                scope="modelops"
                :alt="activeSample.file"
              />
            </div>
          </figure>
        </div>
        <div class="compare-bar">
          <span class="compare-facts">{{ sampleMetricLine(activeSample) }}</span>
          <span v-if="activeSample.group" class="status-tag">{{ activeSample.group }}</span>
          <span class="spacer" />
          <button
            v-if="canSwitch"
            type="button"
            class="switch-btn"
            :disabled="loading"
            @click="nextSampleBatch"
          >
            <Icon name="arrow_sync" :size="12" :class="{ spinning: loading }" />
            <span>{{ mt('switchSamples') }}</span>
          </button>
          <template v-if="samples.length > 1">
            <button
              type="button"
              class="agent-icon-button small"
              :aria-label="mt('previousPage')"
              :title="mt('previousPage')"
              @click="stepSample(-1)"
            >
              <Icon name="chevron_left" :size="15" />
            </button>
            <span class="compare-index">{{ (activeIndex ?? 0) + 1 }} / {{ samples.length }}</span>
            <button
              type="button"
              class="agent-icon-button small"
              :aria-label="mt('nextPage')"
              :title="mt('nextPage')"
              @click="stepSample(1)"
            >
              <Icon name="chevron_right" :size="15" />
            </button>
          </template>
        </div>
      </div>
    </YDialog>
  </section>
</template>

<style scoped>
.cv-preview-strip {
  display: grid;
  gap: 8px;
}
.strip-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.strip-title {
  font-size: var(--yz-fs-xs);
  font-weight: 600;
  color: var(--yz-muted);
}
.loading-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.range-readout {
  font-size: var(--yz-fs-xs);
  color: var(--yz-faint);
  font-variant-numeric: tabular-nums;
}
.spacer {
  flex: 1;
}
.switch-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
  color: var(--yz-text);
  font: inherit;
  font-size: var(--yz-fs-xs);
  cursor: pointer;
  transition:
    background 120ms var(--yz-ease),
    border-color 120ms var(--yz-ease);
}
.switch-btn:hover:not(:disabled) {
  background: var(--yz-hover);
  border-color: var(--yz-border-strong);
}
.switch-btn:disabled {
  opacity: 0.6;
  cursor: default;
}
.spinning {
  animation: icon-spin 0.9s linear infinite;
}
@keyframes icon-spin {
  to {
    transform: rotate(360deg);
  }
}
.mode-pills {
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.mode-pills button {
  height: 22px;
  padding: 0 8px;
  border: 0;
  border-radius: calc(var(--yz-radius) - 2px);
  background: transparent;
  color: var(--yz-muted);
  font: inherit;
  font-size: var(--yz-fs-xs);
  cursor: pointer;
  transition:
    background 120ms var(--yz-ease),
    color 120ms var(--yz-ease);
}
.mode-pills button.active {
  background: var(--yz-panel);
  color: var(--yz-text);
  font-weight: 500;
  box-shadow: var(--yz-shadow-sm);
}
.thumb-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 8px;
  transition: opacity 150ms var(--yz-ease);
}
.thumb-grid.is-switching {
  opacity: 0.72;
}
.thumb-skeleton {
  display: grid;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  overflow: hidden;
  background: var(--yz-panel);
}
.skeleton-media {
  aspect-ratio: 4 / 3;
  display: grid;
  place-items: center;
  background: linear-gradient(
    105deg,
    var(--yz-subtle) 25%,
    color-mix(in srgb, var(--yz-hover) 72%, var(--yz-panel)) 50%,
    var(--yz-subtle) 75%
  );
  background-size: 200% 100%;
  animation: skeleton-flow 1.5s ease-in-out infinite;
}
.skeleton-caption {
  height: 25px;
  border-top: 1px solid var(--yz-border);
  background: var(--yz-panel);
}
@keyframes skeleton-flow {
  0% {
    background-position: 100% 0;
  }
  100% {
    background-position: -100% 0;
  }
}
.thumb-card {
  display: grid;
  padding: 0;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-bg);
  overflow: hidden;
  cursor: pointer;
  text-align: left;
  font: inherit;
  transition:
    border-color 140ms var(--yz-ease),
    box-shadow 140ms var(--yz-ease),
    transform 120ms var(--yz-ease-snappy);
}
.thumb-card:hover {
  border-color: color-mix(in srgb, var(--yz-accent) 45%, var(--yz-border));
  box-shadow: var(--yz-shadow-sm);
  transform: translateY(-1px);
}
.thumb-media {
  position: relative;
  aspect-ratio: 4 / 3;
  background: var(--yz-subtle);
  overflow: hidden;
}
.thumb-media :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.thumb-flag {
  position: absolute;
  top: 6px;
  left: 6px;
  padding: 1px 6px;
  border-radius: var(--yz-radius-sm);
  background: var(--yz-warning-soft);
  color: var(--yz-warning);
  font-size: 10.5px;
  font-weight: 600;
}
.thumb-zoom {
  position: absolute;
  top: 6px;
  right: 6px;
  width: 22px;
  height: 22px;
  display: grid;
  place-items: center;
  border-radius: var(--yz-radius-sm);
  background: color-mix(in srgb, var(--yz-panel) 84%, transparent);
  color: var(--yz-text);
  opacity: 0;
  transition: opacity 140ms var(--yz-ease);
}
.thumb-card:hover .thumb-zoom,
.thumb-card:focus-visible .thumb-zoom {
  opacity: 1;
}
.thumb-caption {
  padding: 5px 8px;
  border-top: 1px solid var(--yz-border);
  background: var(--yz-panel);
}
.thumb-metric {
  display: block;
  font-size: 11px;
  color: var(--yz-text);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.compare-dialog {
  display: grid;
  gap: 12px;
  padding: 14px 18px 16px;
}
.compare-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.compare-pair figure,
.compare-single {
  margin: 0;
  display: grid;
  gap: 6px;
}
.compare-pair figcaption {
  font-size: var(--yz-fs-xs);
  font-weight: 600;
  color: var(--yz-muted);
}
.compare-frame {
  display: grid;
  place-items: center;
  min-height: 260px;
  border-radius: var(--yz-radius);
  border: 1px solid var(--yz-border);
  background: var(--yz-subtle);
  overflow: hidden;
}
.compare-frame :deep(img),
.compare-single :deep(img) {
  width: 100%;
  max-height: 62vh;
  object-fit: contain;
  display: block;
}
.compare-single :deep(img) {
  border-radius: var(--yz-radius);
  border: 1px solid var(--yz-border);
  background: var(--yz-subtle);
}
.compare-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--yz-fs-sm);
  font-variant-numeric: tabular-nums;
}
.compare-facts {
  font-weight: 500;
  color: var(--yz-text);
}
.compare-index {
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
</style>
