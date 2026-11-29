<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AuthorizedImage from '../agentic/AuthorizedImage.vue'
import type { components } from '../api/schema'
import Icon from '../app/Icon.vue'
import { useDialogLayer } from '../ui/layers'
import { mt } from './zh-CN'

type DatasetSample = components['schemas']['DatasetSample']

const open = defineModel<boolean>({ required: true })
const props = defineProps<{
  samples: DatasetSample[]
  index: number
  total: number
  offset: number
  datasetId: string
  taskType: string
  loadingPage?: boolean
}>()
const emit = defineEmits<{
  'update:index': [value: number]
  requestPage: [delta: number]
  annotate: [imageId: string]
}>()

const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
const overlay = ref(true)
const scale = ref(1)
const pan = ref({ x: 0, y: 0 })
const dragging = ref(false)
let dragOrigin: { pointerId: number; x: number; y: number; panX: number; panY: number } | undefined

const sample = computed(() => props.samples[props.index])
const globalNumber = computed(() => (sample.value ? props.offset + props.index + 1 : 0))
const canPrev = computed(() => !props.loadingPage && (props.index > 0 || props.offset > 0))
const canNext = computed(
  () =>
    !props.loadingPage &&
    (props.index < props.samples.length - 1 || props.offset + props.samples.length < props.total),
)
const unitLabel = computed(() =>
  props.taskType === 'image_classification'
    ? mt('labels')
    : props.taskType === 'semantic_segmentation'
      ? mt('regions')
      : mt('objects'),
)

const imageSrc = (item: DatasetSample, full = true) => {
  const separator = item.preview_url.includes('?') ? '&' : '?'
  return `${item.preview_url}${separator}overlay=${overlay.value}&full=${full}`
}

function resetTransform() {
  scale.value = 1
  pan.value = { x: 0, y: 0 }
}

function zoom(factor: number) {
  const next = Math.min(5, Math.max(0.5, Number((scale.value * factor).toFixed(2))))
  scale.value = next
  if (next <= 1) pan.value = { x: 0, y: 0 }
}

function toggleDoubleClick() {
  if (scale.value > 1.05) resetTransform()
  else scale.value = 2
}

function onWheel(event: WheelEvent) {
  event.preventDefault()
  zoom(event.deltaY < 0 ? 1.2 : 1 / 1.2)
}

function startPan(event: PointerEvent) {
  if (scale.value <= 1 || event.button !== 0) return
  const target = event.currentTarget as HTMLElement
  target.setPointerCapture(event.pointerId)
  dragging.value = true
  dragOrigin = {
    pointerId: event.pointerId,
    x: event.clientX,
    y: event.clientY,
    panX: pan.value.x,
    panY: pan.value.y,
  }
}

function movePan(event: PointerEvent) {
  if (!dragOrigin || dragOrigin.pointerId !== event.pointerId) return
  pan.value = {
    x: dragOrigin.panX + event.clientX - dragOrigin.x,
    y: dragOrigin.panY + event.clientY - dragOrigin.y,
  }
}

function endPan(event: PointerEvent) {
  if (!dragOrigin || dragOrigin.pointerId !== event.pointerId) return
  dragging.value = false
  dragOrigin = undefined
}

function prev() {
  if (!canPrev.value) return
  if (props.index > 0) emit('update:index', props.index - 1)
  else emit('requestPage', -1)
}

function next() {
  if (!canNext.value) return
  if (props.index < props.samples.length - 1) emit('update:index', props.index + 1)
  else emit('requestPage', 1)
}

function openAnnotator() {
  if (!sample.value) return
  const id = sample.value.id
  open.value = false
  emit('annotate', id)
}

function onKeydown(event: KeyboardEvent) {
  if (!open.value) return
  const target = event.target as HTMLElement | null
  if (target?.closest('input, select, textarea, [contenteditable]')) return
  if (event.key === 'ArrowLeft') {
    event.preventDefault()
    prev()
  } else if (event.key === 'ArrowRight') {
    event.preventDefault()
    next()
  } else if (event.key === '+' || event.key === '=') {
    event.preventDefault()
    zoom(1.25)
  } else if (event.key === '-') {
    event.preventDefault()
    zoom(0.8)
  } else if (event.key === '0') {
    event.preventDefault()
    resetTransform()
  } else if (event.key === ' ') {
    if (target?.closest('button')) return
    event.preventDefault()
    overlay.value = !overlay.value
  }
}

watch(
  () => [open.value, sample.value?.id],
  ([isOpen]) => {
    if (isOpen) resetTransform()
  },
)
onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <el-dialog
    v-model="open"
    :z-index="layer"
    :close-on-press-escape="canCloseOnEscape"
    :title="sample?.file.split('/').at(-1) ?? mt('datasetPreview')"
    width="min(92vw, 940px)"
    append-to-body
    class="agent-dialog sample-lightbox-dialog"
  >
    <div v-if="sample" class="lightbox-root">
      <div class="lightbox-toolbar">
        <div class="toolbar-group">
          <button
            type="button"
            class="button small"
            :class="{ active: overlay }"
            :aria-pressed="overlay"
            @click="overlay = !overlay"
          >
            <Icon :name="overlay ? 'eye' : 'eye_off'" :size="15" />
            <span>{{ mt(overlay ? 'showOverlay' : 'originalImage') }}</span>
          </button>
          <div class="zoom-cluster">
            <button
              type="button"
              class="agent-icon-button small"
              :title="mt('zoomOut')"
              :aria-label="mt('zoomOut')"
              @click="zoom(0.8)"
            >
              <Icon name="zoom_out" :size="15" />
            </button>
            <span class="zoom-readout mono">{{ Math.round(scale * 100) }}%</span>
            <button
              type="button"
              class="agent-icon-button small"
              :title="mt('zoomIn')"
              :aria-label="mt('zoomIn')"
              @click="zoom(1.25)"
            >
              <Icon name="zoom_in" :size="15" />
            </button>
            <button type="button" class="button small" @click="resetTransform">
              {{ mt('annotationFit') }}
            </button>
          </div>
        </div>
        <div class="toolbar-group">
          <span class="mono count-readout">{{ globalNumber }} / {{ total }}</span>
          <button type="button" class="button small primary" @click="openAnnotator">
            <Icon name="edit" :size="14" />{{ mt('openInAnnotator') }}
          </button>
        </div>
      </div>

      <div
        class="lightbox-stage"
        :class="{ zoomable: scale > 1, dragging }"
        @wheel="onWheel"
        @dblclick="toggleDoubleClick"
        @pointerdown="startPan"
        @pointermove="movePan"
        @pointerup="endPan"
        @pointercancel="endPan"
      >
        <button
          type="button"
          class="stage-nav prev"
          :disabled="!canPrev"
          :aria-label="mt('previousPage')"
          @click.stop="prev"
        >
          <Icon name="chevron_left" :size="20" />
        </button>
        <div
          class="stage-transform"
          :style="{
            transform: `translate(${pan.x}px, ${pan.y}px) scale(${scale})`,
          }"
        >
          <AuthorizedImage :src="imageSrc(sample, true)" scope="modelops" :alt="sample.file" />
        </div>
        <button
          type="button"
          class="stage-nav next"
          :disabled="!canNext"
          :aria-label="mt('nextPage')"
          @click.stop="next"
        >
          <Icon name="chevron_right" :size="20" />
        </button>
      </div>

      <div class="lightbox-meta">
        <span class="mono path-label" :title="sample.file">{{ sample.file }}</span>
        <span class="mono">{{ sample.width }} × {{ sample.height }}</span>
        <span>{{ sample.object_count }} {{ unitLabel }}</span>
        <span v-for="(count, name) in sample.class_counts" :key="name" class="status-tag"
          >{{ name }} {{ count }}</span
        >
        <span v-if="sample.group" class="mono group-badge">{{ sample.group }}</span>
      </div>

      <div v-if="samples.length > 1" class="filmstrip">
        <button
          v-for="(item, idx) in samples"
          :key="item.id"
          type="button"
          class="film-item"
          :class="{ active: idx === index }"
          :title="item.file.split('/').at(-1)"
          @click="emit('update:index', idx)"
        >
          <AuthorizedImage :src="imageSrc(item, false)" scope="modelops" :alt="item.file" />
        </button>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.lightbox-root {
  display: grid;
  gap: 12px;
}
.lightbox-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}
.toolbar-group {
  display: flex;
  align-items: center;
  gap: 8px;
}
.button.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.zoom-cluster {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 4px;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  background: var(--yz-subtle);
}
.zoom-readout {
  min-width: 44px;
  text-align: center;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.count-readout {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
}
.lightbox-stage {
  position: relative;
  display: grid;
  place-items: center;
  height: clamp(320px, 56vh, 620px);
  overflow: hidden;
  border-radius: 12px;
  background: #141c26;
  user-select: none;
  touch-action: none;
}
.lightbox-stage.zoomable {
  cursor: grab;
}
.lightbox-stage.dragging {
  cursor: grabbing;
}
.stage-transform {
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  transition: transform 90ms ease-out;
}
.lightbox-stage.dragging .stage-transform {
  transition: none;
}
.stage-transform :deep(img) {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  pointer-events: none;
}
.stage-nav {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 2;
  display: grid;
  place-items: center;
  width: 36px;
  height: 52px;
  border: 1px solid rgb(255 255 255 / 16%);
  border-radius: 10px;
  background: rgb(20 28 38 / 72%);
  color: #f8fafc;
  backdrop-filter: blur(8px);
  cursor: pointer;
  transition: background 140ms var(--yz-ease);
}
.stage-nav:hover:not(:disabled) {
  background: rgb(20 28 38 / 92%);
}
.stage-nav:disabled {
  opacity: 0.28;
  cursor: default;
}
.stage-nav.prev {
  left: 10px;
}
.stage-nav.next {
  right: 10px;
}
.lightbox-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.path-label {
  color: var(--yz-text);
  overflow-wrap: anywhere;
}
.group-badge {
  margin-left: auto;
}
.filmstrip {
  display: flex;
  gap: 6px;
  overflow-x: auto;
  padding: 4px 2px;
}
.film-item {
  flex: none;
  width: 64px;
  height: 48px;
  padding: 0;
  overflow: hidden;
  border: 2px solid transparent;
  border-radius: 7px;
  background: var(--yz-subtle);
  cursor: pointer;
  opacity: 0.7;
  transition:
    opacity 120ms var(--yz-ease),
    border-color 120ms var(--yz-ease);
}
.film-item:hover {
  opacity: 0.95;
}
.film-item.active {
  opacity: 1;
  border-color: var(--yz-accent);
}
.film-item :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
