<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { formatShortcut } from '../app/shortcuts'
import {
  applyContrast,
  cachedAppearance,
  contrastRange,
  defaultAppearance,
  normalizeAppearance,
  stepZoom,
  zoomSteps,
  type Appearance,
} from '../app/appearance'

const store = useWorkbench()
const current = computed(() =>
  normalizeAppearance(store.preferences.appearance ?? cachedAppearance()),
)
function set(patch: Partial<Appearance>) {
  void store.perform(() => store.setAppearance(patch))
}

// Contrast previews live while dragging and persists on release.
const contrast = ref(current.value.contrast)
watch(
  () => current.value.contrast,
  (value) => (contrast.value = value),
)
function previewContrast(value: number) {
  contrast.value = value
  applyContrast(value)
}
const contrastMarks = { [defaultAppearance.contrast]: '' }

// Zoom moves between discrete stops. Dragging only moves a draft (value and preview follow it)
// and commits on release, so the window does not rescale under the pointer.
const zoomIndex = computed(() =>
  zoomSteps.indexOf(current.value.zoom as (typeof zoomSteps)[number]),
)
const draft = ref<number | null>(null)
const shownIndex = computed(() => draft.value ?? zoomIndex.value)
const shownZoom = computed(() => zoomSteps[shownIndex.value])
const defaultIndex = zoomSteps.indexOf(defaultAppearance.zoom as (typeof zoomSteps)[number])
const fill = computed(() => `${(shownIndex.value / (zoomSteps.length - 1)) * 100}%`)
function setZoom(zoom: number) {
  if (zoom !== current.value.zoom) set({ zoom })
}
function indexAt(event: PointerEvent) {
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
  return Math.round(ratio * (zoomSteps.length - 1))
}
function dragStart(event: PointerEvent) {
  if (event.button !== 0) return
  const rail = event.currentTarget as HTMLElement
  rail.setPointerCapture(event.pointerId)
  rail.focus()
  draft.value = indexAt(event)
  event.preventDefault()
}
function dragMove(event: PointerEvent) {
  if (draft.value !== null) draft.value = indexAt(event)
}
function dragEnd(event: PointerEvent) {
  if (draft.value === null) return
  const index = indexAt(event)
  draft.value = null
  setZoom(zoomSteps[index])
}
function zoomKey(event: KeyboardEvent) {
  const moves: Record<string, number> = {
    ArrowLeft: -1,
    ArrowDown: -1,
    ArrowRight: 1,
    ArrowUp: 1,
  }
  if (event.key === 'Home') setZoom(zoomSteps[0])
  else if (event.key === 'End') setZoom(zoomSteps[zoomSteps.length - 1])
  else if (moves[event.key]) setZoom(stepZoom(current.value.zoom, moves[event.key] as -1 | 1))
  else return
  event.preventDefault()
}
const titles = computed(() => ({
  zoomOut: `${t('zoomOut')}  ${formatShortcut('Ctrl+-')}`,
  zoomIn: `${t('zoomIn')}  ${formatShortcut('Ctrl+=')}`,
  zoomReset: `${t('reset')}  ${formatShortcut('Ctrl+0')}`,
}))
</script>
<template>
  <div class="scale-cards">
    <div class="scale-card" data-testid="appearance-contrast">
      <div class="contrast-preview" aria-hidden="true">
        <div class="cp-panel">
          <span class="cp-head"
            ><b>{{ t('fontSample') }}</b
            ><i class="cp-faint"
          /></span>
          <span class="cp-row"><i class="cp-muted" /><i class="cp-text" /></span>
          <span class="cp-row selected"><i class="cp-muted" /><i class="cp-text" /></span>
          <span class="cp-row"><i class="cp-muted short" /><i class="cp-faint" /></span>
        </div>
      </div>
      <div class="scale-head">
        <span class="scale-name">{{ t('contrast') }}</span>
        <button
          class="icon-button scale-reset"
          :class="{ hidden: current.contrast === defaultAppearance.contrast }"
          :title="t('reset')"
          :aria-label="t('reset')"
          @click="set({ contrast: defaultAppearance.contrast })"
        >
          <Icon name="arrow_reset" :size="15" />
        </button>
        <span class="scale-value">{{ contrast }}<small>%</small></span>
      </div>
      <div class="scale-control">
        <span class="contrast-end low" aria-hidden="true">A</span>
        <el-slider
          :model-value="contrast"
          :min="contrastRange.min"
          :max="contrastRange.max"
          :step="contrastRange.step"
          :marks="contrastMarks"
          :show-tooltip="false"
          :aria-label="t('contrast')"
          @input="(value: number | number[]) => previewContrast(Number(value))"
          @change="(value: number | number[]) => set({ contrast: Number(value) })"
        />
        <span class="contrast-end high" aria-hidden="true">A</span>
      </div>
    </div>

    <div class="scale-card" data-testid="appearance-zoom">
      <div class="zoom-preview" aria-hidden="true">
        <div class="zp-window">
          <div class="zp-content" :style="{ '--zp': shownZoom / 100 }">
            <i class="zp-titlebar" />
            <span class="zp-body">
              <i class="zp-rail" />
              <span class="zp-canvas">
                <b class="zp-heading">Aa</b>
                <b /><b /><b />
                <b class="zp-primary" />
              </span>
            </span>
          </div>
        </div>
      </div>
      <div class="scale-head">
        <span class="scale-name">{{ t('interfaceZoom') }}</span>
        <button
          class="icon-button scale-reset"
          :class="{ hidden: current.zoom === defaultAppearance.zoom }"
          :title="titles.zoomReset"
          :aria-label="t('reset')"
          @click="setZoom(defaultAppearance.zoom)"
        >
          <Icon name="arrow_reset" :size="15" />
        </button>
        <span class="scale-value">{{ shownZoom }}<small>%</small></span>
      </div>
      <div class="scale-control">
        <button
          class="icon-button step"
          :title="titles.zoomOut"
          :aria-label="t('zoomOut')"
          :disabled="zoomIndex === 0"
          @click="setZoom(stepZoom(current.zoom, -1))"
        >
          <Icon name="subtract" :size="14" />
        </button>
        <div
          class="zoom-rail"
          role="slider"
          tabindex="0"
          :aria-label="t('interfaceZoom')"
          :aria-valuemin="zoomSteps[0]"
          :aria-valuemax="zoomSteps[zoomSteps.length - 1]"
          :aria-valuenow="current.zoom"
          :aria-valuetext="`${current.zoom}%`"
          :class="{ dragging: draft !== null }"
          :style="{ '--fill': fill }"
          @keydown="zoomKey"
          @pointerdown="dragStart"
          @pointermove="dragMove"
          @pointerup="dragEnd"
          @pointercancel="draft = null"
        >
          <i class="zoom-track" />
          <i
            v-for="(step, index) in zoomSteps"
            :key="step"
            class="zoom-stop"
            :class="{
              passed: index < shownIndex,
              active: index === shownIndex,
              origin: index === defaultIndex,
            }"
            :style="{ left: `${(index / (zoomSteps.length - 1)) * 100}%` }"
          />
        </div>
        <button
          class="icon-button step"
          :title="titles.zoomIn"
          :aria-label="t('zoomIn')"
          :disabled="zoomIndex === zoomSteps.length - 1"
          @click="setZoom(stepZoom(current.zoom, 1))"
        >
          <Icon name="add" :size="14" />
        </button>
      </div>
    </div>
  </div>
</template>
<style scoped>
.scale-cards {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.scale-card {
  display: flex;
  flex-direction: column;
  padding: 8px 8px 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  transition: border-color 0.12s;
}
.scale-card:hover,
.scale-card:focus-within {
  border-color: var(--yz-border-strong);
}

/* ---------- Shared preview frame ---------- */
.contrast-preview,
.zoom-preview {
  height: 112px;
  border-radius: var(--yz-radius);
  border: 1px solid var(--yz-border);
  background: var(--yz-bg);
  overflow: hidden;
  display: flex;
}

/* Live sample: every part reads the global tokens, so it follows the slider while dragging. */
.contrast-preview {
  padding: 10px 14px;
}
.cp-panel {
  flex: 1;
  display: flex;
  flex-direction: column;
  padding: 8px 0 0;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
  overflow: hidden;
}
.cp-panel > span {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 0 10px;
}
.cp-panel i {
  display: block;
  height: 5px;
  border-radius: 3px;
}
.cp-head {
  height: 18px;
  margin-bottom: 2px;
}
.cp-head b {
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  color: var(--yz-text);
  white-space: nowrap;
}
.cp-row {
  height: 18px;
  border-top: 1px solid var(--yz-border);
}
.cp-row.selected {
  background: var(--yz-selected);
  box-shadow: inset 2px 0 0 var(--yz-accent);
}
.cp-muted {
  width: 38%;
  background: var(--yz-muted);
}
.cp-muted.short {
  width: 26%;
}
.cp-text {
  width: 22%;
  background: var(--yz-text);
}
.cp-faint {
  width: 16%;
  background: var(--yz-faint);
}

/* Window mock: the content scales inside a fixed frame, so higher zoom shows less of it. */
.zoom-preview {
  align-items: flex-end;
  justify-content: center;
  padding: 14px 18px 0;
}
.zp-window {
  position: relative;
  width: 100%;
  height: 100%;
  border: 1px solid var(--yz-border-strong);
  border-bottom: 0;
  border-radius: var(--yz-radius) var(--yz-radius) 0 0;
  background: var(--yz-panel);
  overflow: hidden;
  box-shadow: var(--yz-shadow-sm);
}
.zp-content {
  position: absolute;
  inset: 0 auto auto 0;
  width: calc(100% / var(--zp));
  height: calc(100% / var(--zp));
  transform: scale(var(--zp));
  transform-origin: 0 0;
  display: flex;
  flex-direction: column;
  transition:
    transform 0.22s var(--yz-ease-spring),
    width 0.22s var(--yz-ease-spring),
    height 0.22s var(--yz-ease-spring);
}
.zp-content i,
.zp-content b {
  display: block;
}
.zp-titlebar {
  flex: none;
  height: 12px;
  background: var(--yz-titlebar);
  border-bottom: 1px solid var(--yz-border);
}
.zp-body {
  flex: 1;
  display: flex;
  min-height: 0;
}
.zp-rail {
  width: 26px;
  flex: none;
  background: var(--yz-rail);
  border-right: 1px solid var(--yz-rail-border);
}
.zp-canvas {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 8px 10px;
  min-width: 0;
}
.zp-canvas b {
  flex: none;
  height: 5px;
  width: 72%;
  border-radius: 3px;
  background: var(--yz-border-strong);
}
.zp-canvas b:nth-child(3) {
  width: 54%;
}
.zp-canvas b:nth-child(4) {
  width: 63%;
}
.zp-canvas .zp-heading {
  height: auto;
  width: auto;
  background: none;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.1;
  color: var(--yz-text);
}
.zp-canvas .zp-primary {
  margin-top: 3px;
  width: 30%;
  height: 10px;
  border-radius: var(--yz-radius-sm);
  background: var(--yz-primary);
}

/* ---------- Head and controls ---------- */
.scale-head {
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 10px 4px 2px;
}
.scale-name {
  flex: 1;
  font-weight: 500;
  color: var(--yz-text);
}
.scale-value {
  font-size: var(--yz-fs-lg);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--yz-text);
  line-height: 1;
}
.scale-value small {
  margin-left: 1px;
  font-size: var(--yz-fs-sm);
  font-weight: 500;
  color: var(--yz-muted);
}
.scale-reset {
  align-self: center;
  width: 22px;
  height: 22px;
}
.scale-reset.hidden {
  visibility: hidden;
}
.scale-control {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 32px;
  padding: 0 4px;
}
.scale-control .el-slider {
  flex: 1;
  --el-slider-button-size: 16px;
}
.scale-control :deep(.el-slider__stop) {
  width: 2px;
  height: 10px;
  top: -3px;
  border-radius: 1px;
  background: var(--yz-border-strong);
  transform: translateX(-50%);
}
.contrast-end {
  flex: none;
  width: 14px;
  text-align: center;
  font-size: 15px;
  line-height: 1;
}
.contrast-end.low {
  color: var(--yz-faint);
  opacity: 0.6;
  font-weight: 400;
}
.contrast-end.high {
  color: var(--yz-text);
  font-weight: 800;
}
.step {
  width: 24px;
  height: 24px;
  border: 1px solid var(--yz-border);
  border-radius: 50%;
  color: var(--yz-text);
}
.step:hover:not(:disabled) {
  border-color: var(--yz-border-strong);
}

/* Stop rail: discrete browser-like zoom levels. */
.zoom-rail {
  position: relative;
  flex: 1;
  height: 22px;
  margin: 0 8px;
  border-radius: var(--yz-radius-sm);
  outline-offset: 4px;
  cursor: pointer;
  touch-action: none;
}
.zoom-rail.dragging {
  cursor: grabbing;
}
.zoom-track {
  position: absolute;
  inset: 50% 0 auto;
  height: 4px;
  margin-top: -2px;
  border-radius: 2px;
  background: linear-gradient(90deg, var(--yz-accent) var(--fill), var(--yz-hover) var(--fill));
  transition: background 0.2s;
}
.zoom-stop {
  position: absolute;
  top: 50%;
  width: 14px;
  height: 14px;
  padding: 0;
  border: 0;
  transform: translate(-50%, -50%);
}
.zoom-stop::after {
  content: '';
  position: absolute;
  inset: 50% auto auto 50%;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--yz-border-strong);
  transform: translate(-50%, -50%);
  transition:
    width 0.15s var(--yz-ease-spring),
    height 0.15s var(--yz-ease-spring),
    background 0.15s;
}
.zoom-stop.origin::after {
  width: 2px;
  height: 10px;
  border-radius: 1px;
}
.zoom-stop.passed::after {
  background: var(--yz-on-accent);
  opacity: 0.7;
}
.zoom-rail:not(.dragging) .zoom-stop:not(.active):hover::after {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--yz-accent);
  opacity: 1;
}
.zoom-stop.active::after {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--yz-panel);
  border: 2px solid var(--yz-accent);
  box-sizing: border-box;
  box-shadow: var(--yz-shadow-sm);
  opacity: 1;
}
</style>
