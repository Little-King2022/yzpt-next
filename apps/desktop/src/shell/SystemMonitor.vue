<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { useWorkbench } from '../stores/workbench'
import TelemetryDashboard, {
  type SystemTelemetry,
  type TelemetryTabId,
} from './TelemetryDashboard.vue'
import {
  clickMonitorPill,
  createMonitorPopoverState,
  dismissMonitorPopover,
  hoverMonitorPill,
  isMonitorPopoverOpen,
  leaveMonitorPill,
  loadLevel,
  selectMonitorTab,
  toggleMonitorPin,
  type MetricPillId,
} from './telemetry'

const HISTORY_LIMIT = 60
const POLL_IDLE_MS = 1500
const POLL_ACTIVE_MS = 1000
const FLOAT_WIDTH = 444
const FLOAT_STORAGE_KEY = 'yzpt.monitor.floatingPos'

const store = useWorkbench()
const root = ref<HTMLElement>()

const history = ref<SystemTelemetry[]>([])
const popover = ref(createMonitorPopoverState())
const floating = ref(false)
const osDetached = ref(false)
const selectedGpuIndex = ref(0)
const floatPos = ref(loadFloatPosition())

let pollTimer: ReturnType<typeof setTimeout> | undefined
let openTimer: ReturnType<typeof setTimeout> | undefined
let closeTimer: ReturnType<typeof setTimeout> | undefined
let stopDetached: (() => void) | undefined
let inflight = false
let disposed = false

const detached = computed(() => floating.value || osDetached.value)
const popoverOpen = computed(() => isMonitorPopoverOpen(popover.value, detached.value))
const activeView = computed(() => popoverOpen.value || floating.value)
const activeTab = computed(() => popover.value.activeTab)
const pinned = computed(() => popover.value.pinned)
const latest = computed(() => history.value.at(-1) ?? null)

const gpus = computed(() => latest.value?.gpus ?? [])
const activeGpu = computed(() => gpus.value[selectedGpuIndex.value] ?? gpus.value[0] ?? null)
const hasGpu = computed(() => gpus.value.length > 0)

const cpuPct = computed(() => latest.value?.cpu.percent ?? 0)
const memPct = computed(() => latest.value?.memory.percent ?? 0)
const gpuPct = computed(() => activeGpu.value?.utilization_percent ?? 0)

const cpuLevel = computed(() => loadLevel(cpuPct.value))
const memLevel = computed(() => loadLevel(memPct.value))
const gpuLevel = computed(() => loadLevel(gpuPct.value))

function loadFloatPosition() {
  const fallback = {
    x: Math.max(16, window.innerWidth - FLOAT_WIDTH - 24),
    y: Math.max(48, window.innerHeight - 480),
  }
  try {
    const raw = localStorage.getItem(FLOAT_STORAGE_KEY)
    if (!raw) return fallback
    const parsed = JSON.parse(raw) as { x?: unknown; y?: unknown }
    if (typeof parsed.x === 'number' && typeof parsed.y === 'number') {
      return clampFloatPosition(parsed.x, parsed.y)
    }
  } catch {
    /* Ignore malformed storage. */
  }
  return fallback
}

function clampFloatPosition(x: number, y: number) {
  return {
    x: Math.max(8, Math.min(window.innerWidth - 160, Math.round(x))),
    y: Math.max(36, Math.min(window.innerHeight - 96, Math.round(y))),
  }
}

function saveFloatPosition(pos: { x: number; y: number }) {
  try {
    localStorage.setItem(FLOAT_STORAGE_KEY, JSON.stringify(pos))
  } catch {
    /* Storage optional. */
  }
}

async function fetchTelemetry() {
  if (disposed || inflight || !store.connected || document.hidden) return
  inflight = true
  try {
    const result = await api().GET('/api/v1/system/telemetry')
    if (result.data && !disposed) {
      const next = [...history.value, result.data]
      if (next.length > HISTORY_LIMIT) next.splice(0, next.length - HISTORY_LIMIT)
      history.value = next
    }
  } catch {
    // Telemetry is non-critical; next cycle retries quietly without toast noise.
  } finally {
    inflight = false
    scheduleNext()
  }
}

function scheduleNext() {
  clearTimeout(pollTimer)
  if (disposed || !store.connected || document.hidden) return
  const interval = activeView.value ? POLL_ACTIVE_MS : POLL_IDLE_MS
  pollTimer = setTimeout(() => void fetchTelemetry(), interval)
}

function clearHoverTimers() {
  clearTimeout(openTimer)
  clearTimeout(closeTimer)
}

function scheduleHoverOpen() {
  clearHoverTimers()
  if (detached.value) return
  if (popoverOpen.value) {
    popover.value = { ...popover.value, hovered: true }
    return
  }
  openTimer = setTimeout(() => {
    popover.value = { ...popover.value, hovered: true }
  }, 150)
}

function onClusterEnter() {
  scheduleHoverOpen()
}

function onClusterLeave() {
  clearHoverTimers()
  if (pinned.value) return
  closeTimer = setTimeout(() => {
    popover.value = { ...popover.value, hovered: false }
  }, 240)
}

function onPillEnter(pill: MetricPillId) {
  popover.value = hoverMonitorPill(popover.value, pill, detached.value)
  if (!detached.value && !popoverOpen.value) {
    scheduleHoverOpen()
  }
}

function onPillLeave(pill: MetricPillId) {
  popover.value = leaveMonitorPill(popover.value, pill)
}

function onPillClick(pill: MetricPillId) {
  clearHoverTimers()
  popover.value = clickMonitorPill(popover.value, pill, detached.value)
  if (osDetached.value && window.yzpt?.monitor) {
    void window.yzpt.monitor.openWindow({
      tab: pill,
      gpuIndex: selectedGpuIndex.value,
      gpuLabel: store.gpu,
    })
  }
}

function onDashboardTabSelect(tab: TelemetryTabId) {
  popover.value = selectMonitorTab(popover.value, tab)
}

function togglePin() {
  clearHoverTimers()
  popover.value = toggleMonitorPin(popover.value)
}

function closePopover() {
  clearHoverTimers()
  popover.value = dismissMonitorPopover(popover.value, true)
}

async function detachToWindow() {
  clearHoverTimers()
  popover.value = dismissMonitorPopover(popover.value, true)
  const monitorApi = window.yzpt?.monitor
  if (monitorApi) {
    try {
      const snapshot = JSON.parse(JSON.stringify(history.value)) as SystemTelemetry[]
      const opened = await monitorApi.openWindow({
        tab: activeTab.value,
        gpuIndex: selectedGpuIndex.value,
        gpuLabel: store.gpu,
        history: snapshot,
      })
      if (opened) {
        osDetached.value = true
        floating.value = false
        return
      }
    } catch {
      /* Fall back to in-app floating draggable window if Electron main has not reloaded. */
    }
  }
  floatPos.value = clampFloatPosition(floatPos.value.x, floatPos.value.y)
  floating.value = true
}

function dockFromFloating() {
  floating.value = false
  popover.value = { ...popover.value, pinned: true, clickedOpen: false, clickedTab: null }
}

function closeFloating() {
  floating.value = false
}

function startDragFloating(event: PointerEvent) {
  const target = event.target as HTMLElement | null
  if (target?.closest('button, [role="tab"]')) return
  const element = event.currentTarget as HTMLElement
  element.setPointerCapture(event.pointerId)
  const startOffset = {
    x: event.clientX - floatPos.value.x,
    y: event.clientY - floatPos.value.y,
  }
  const onMove = (moveEvent: PointerEvent) => {
    floatPos.value = clampFloatPosition(
      moveEvent.clientX - startOffset.x,
      moveEvent.clientY - startOffset.y,
    )
  }
  const onUp = () => {
    element.removeEventListener('pointermove', onMove)
    element.removeEventListener('pointerup', onUp)
    element.removeEventListener('pointercancel', onUp)
    saveFloatPosition(floatPos.value)
  }
  element.addEventListener('pointermove', onMove)
  element.addEventListener('pointerup', onUp)
  element.addEventListener('pointercancel', onUp)
}

function onWindowResize() {
  if (floating.value) {
    floatPos.value = clampFloatPosition(floatPos.value.x, floatPos.value.y)
  }
}

function onDocumentPointerDown(event: PointerEvent) {
  if (pinned.value || floating.value) return
  if (!root.value?.contains(event.target as Node)) {
    popover.value = dismissMonitorPopover(popover.value)
  }
}

function onDocumentKeyDown(event: KeyboardEvent) {
  if (event.key === 'Escape' && popoverOpen.value && !pinned.value) {
    popover.value = dismissMonitorPopover(popover.value)
  }
}

function onVisibilityChange() {
  if (!document.hidden && store.connected) {
    void fetchTelemetry()
  } else {
    clearTimeout(pollTimer)
  }
}

watch(
  () => store.connected,
  (ready) => {
    if (ready) {
      void fetchTelemetry()
    } else {
      clearTimeout(pollTimer)
    }
  },
  { immediate: true },
)

watch(activeView, (isActive) => {
  if (isActive && store.connected) {
    clearTimeout(pollTimer)
    void fetchTelemetry()
  }
})

onMounted(async () => {
  window.addEventListener('pointerdown', onDocumentPointerDown)
  window.addEventListener('keydown', onDocumentKeyDown)
  window.addEventListener('resize', onWindowResize)
  document.addEventListener('visibilitychange', onVisibilityChange)
  if (window.yzpt?.monitor) {
    osDetached.value = await window.yzpt.monitor.detached()
    stopDetached = window.yzpt.monitor.onDetached((isOpen) => {
      osDetached.value = isOpen
    })
  }
})

onUnmounted(() => {
  disposed = true
  clearTimeout(pollTimer)
  clearHoverTimers()
  stopDetached?.()
  window.removeEventListener('pointerdown', onDocumentPointerDown)
  window.removeEventListener('keydown', onDocumentKeyDown)
  window.removeEventListener('resize', onWindowResize)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <div
    ref="root"
    class="sys-monitor"
    @pointerenter="onClusterEnter"
    @pointerleave="onClusterLeave"
  >
    <div class="sys-strip" role="group" :aria-label="t('sysMonitor')">
      <!-- CPU indicator -->
      <button
        type="button"
        class="sys-pill sys-pill-cpu"
        :class="[cpuLevel, { active: (popoverOpen || floating || osDetached) && activeTab === 'cpu' }]"
        @pointerenter="onPillEnter('cpu')"
        @pointerleave="onPillLeave('cpu')"
        @click="onPillClick('cpu')"
      >
        <svg class="sys-glyph" viewBox="0 0 14 14" aria-hidden="true">
          <rect x="3.5" y="3.5" width="7" height="7" rx="1.4" />
          <path d="M5.5 1.5v2M8.5 1.5v2M5.5 10.5v2M8.5 10.5v2M1.5 5.5h2M1.5 8.5h2M10.5 5.5h2M10.5 8.5h2" />
        </svg>
        <span class="sys-key">{{ t('sysCpu') }}</span>
        <span class="sys-val mono">{{ latest ? `${Math.round(cpuPct)}%` : '—' }}</span>
      </button>

      <!-- Memory indicator -->
      <button
        type="button"
        class="sys-pill sys-pill-mem"
        :class="[memLevel, { active: (popoverOpen || floating || osDetached) && activeTab === 'memory' }]"
        @pointerenter="onPillEnter('memory')"
        @pointerleave="onPillLeave('memory')"
        @click="onPillClick('memory')"
      >
        <svg class="sys-glyph" viewBox="0 0 14 14" aria-hidden="true">
          <rect x="1.5" y="4" width="11" height="6" rx="1.3" />
          <path d="M4.2 6.2v1.6M7 6.2v1.6M9.8 6.2v1.6M3.5 10v1.6M7 10v1.6M10.5 10v1.6" />
        </svg>
        <span class="sys-key">{{ t('sysMemory') }}</span>
        <span class="sys-val mono">{{ latest ? `${Math.round(memPct)}%` : '—' }}</span>
      </button>

      <!-- GPU indicator -->
      <button
        type="button"
        class="sys-pill sys-pill-gpu"
        :class="[
          hasGpu ? gpuLevel : 'muted',
          {
            active: (popoverOpen || floating || osDetached) && activeTab === 'gpu',
          },
        ]"
        @pointerenter="onPillEnter('gpu')"
        @pointerleave="onPillLeave('gpu')"
        @click="onPillClick('gpu')"
      >
        <Icon name="flash" :size="12" class="sys-gpu-icon" />
        <span class="sys-key">{{ t('sysGpu') }}</span>
        <span class="sys-val mono">{{ activeGpu ? `${Math.round(gpuPct)}%` : '—' }}</span>
      </button>
    </div>

    <!-- Hover / Pinned Detail Dashboard Popover -->
    <div v-if="popoverOpen" class="sys-popover-wrap">
      <section class="sys-popover" role="dialog" :aria-label="t('sysMonitor')">
        <TelemetryDashboard
          :active-tab="activeTab"
          v-model:selected-gpu-index="selectedGpuIndex"
          :history="history"
          :hovered-pill="popover.hoveredPill"
          :gpu-fallback-label="store.gpu"
          @update:active-tab="onDashboardTabSelect"
        >
          <template #actions>
            <button
              type="button"
              class="sys-icon-btn"
              :title="t('sysDetach')"
              :aria-label="t('sysDetach')"
              @click="void detachToWindow()"
            >
              <Icon name="open" :size="13" />
            </button>
            <button
              type="button"
              class="sys-icon-btn"
              :class="{ active: pinned }"
              :aria-pressed="pinned"
              :title="pinned ? t('sysUnpin') : t('sysPin')"
              :aria-label="pinned ? t('sysUnpin') : t('sysPin')"
              @click="togglePin"
            >
              <Icon name="pin" :size="13" />
            </button>
            <button
              v-if="pinned"
              type="button"
              class="sys-icon-btn"
              :title="t('close')"
              :aria-label="t('close')"
              @click="closePopover"
            >
              <Icon name="dismiss" :size="13" />
            </button>
          </template>
        </TelemetryDashboard>
      </section>
    </div>

    <!-- In-App Draggable Floating Window (fallback when native Electron IPC is unavailable) -->
    <Teleport to="body">
      <section
        v-if="floating"
        class="sys-floating-win"
        role="dialog"
        :aria-label="t('sysMonitor')"
        :style="{ left: `${floatPos.x}px`, top: `${floatPos.y}px` }"
      >
        <TelemetryDashboard
          :active-tab="activeTab"
          v-model:selected-gpu-index="selectedGpuIndex"
          :history="history"
          :hovered-pill="popover.hoveredPill"
          :gpu-fallback-label="store.gpu"
          draggable-header
          @update:active-tab="onDashboardTabSelect"
          @header-pointer-down="startDragFloating"
        >
          <template #actions>
            <button
              type="button"
              class="sys-icon-btn"
              :title="t('sysDock')"
              :aria-label="t('sysDock')"
              @click="dockFromFloating"
            >
              <Icon name="arrow_minimize" :size="13" />
            </button>
            <button
              type="button"
              class="sys-icon-btn"
              :title="t('close')"
              :aria-label="t('close')"
              @click="closeFloating"
            >
              <Icon name="dismiss" :size="13" />
            </button>
          </template>
        </TelemetryDashboard>
      </section>
    </Teleport>
  </div>
</template>

<style scoped>
.sys-monitor {
  --yz-tm-cpu: var(--yz-info);
  --yz-tm-mem: var(--yz-accent);
  --yz-tm-gpu: #7357d6;
  --yz-tm-vram: #0d9488;
  position: relative;
  display: inline-flex;
  align-items: center;
  height: 100%;
  flex-shrink: 0;
}
:global(:root[data-theme='dark']) .sys-monitor {
  --yz-tm-gpu: #a78bfa;
  --yz-tm-vram: #2dd4bf;
}

/* ---------- Status bar strip ---------- */
.sys-strip {
  display: inline-flex;
  align-items: center;
  height: 100%;
  border-left: 1px solid var(--yz-border);
}
.sys-pill {
  --pill-accent: var(--yz-muted);
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 100%;
  padding: 0 9px;
  border: 0;
  background: transparent;
  color: var(--yz-muted);
  font: inherit;
  font-size: 11.5px;
  cursor: pointer;
  white-space: nowrap;
  transition:
    background 120ms var(--yz-ease),
    color 120ms var(--yz-ease),
    box-shadow 120ms var(--yz-ease);
}
.sys-pill + .sys-pill {
  border-left: 1px solid color-mix(in srgb, var(--yz-border) 65%, transparent);
}
.sys-pill-cpu {
  --pill-accent: var(--yz-tm-cpu);
}
.sys-pill-mem {
  --pill-accent: var(--yz-tm-mem);
}
.sys-pill-gpu {
  --pill-accent: var(--yz-tm-gpu);
}
.sys-pill.warn {
  --pill-accent: var(--yz-warning);
}
.sys-pill.high {
  --pill-accent: var(--yz-danger);
}
.sys-pill.muted {
  --pill-accent: var(--yz-faint);
}
.sys-pill:hover,
.sys-pill.active {
  background: var(--yz-hover);
  color: var(--yz-text);
}
.sys-pill.active {
  box-shadow: inset 0 2px 0 var(--pill-accent);
}
.sys-pill.warn .sys-val {
  color: var(--yz-warning);
}
.sys-pill.high .sys-val {
  color: var(--yz-danger);
}
.sys-glyph {
  width: 12px;
  height: 12px;
  fill: none;
  stroke: var(--pill-accent);
  stroke-width: 1.3;
  stroke-linecap: round;
  stroke-linejoin: round;
  flex-shrink: 0;
}
.sys-gpu-icon {
  color: var(--pill-accent);
  flex-shrink: 0;
}
.sys-key {
  font-size: 11px;
  color: var(--yz-faint);
}
.sys-pill:hover .sys-key,
.sys-pill.active .sys-key {
  color: var(--yz-muted);
}
.sys-val {
  color: var(--yz-text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  min-width: 28px;
  text-align: right;
}

/* ---------- Popover & floating containers ---------- */
.sys-popover-wrap {
  position: absolute;
  right: 0;
  bottom: 100%;
  padding-bottom: 8px;
  z-index: var(--yz-layer-workbench-popover);
}
.sys-popover {
  width: 444px;
  max-width: calc(100vw - 24px);
  background: var(--yz-panel);
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-xl);
  box-shadow: var(--yz-shadow-lg);
  overflow: hidden;
  animation: y-pop-up 160ms var(--yz-ease-spring);
}
.sys-floating-win {
  position: fixed;
  width: 444px;
  max-width: calc(100vw - 16px);
  max-height: calc(100vh - 56px);
  display: flex;
  flex-direction: column;
  background: var(--yz-panel);
  border: 1px solid var(--yz-border-strong);
  border-radius: var(--yz-radius-xl);
  box-shadow: var(--yz-shadow-lg);
  z-index: var(--yz-layer-workbench-popover);
  overflow: hidden;
}
.sys-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--yz-radius);
  background: transparent;
  color: var(--yz-muted);
  cursor: pointer;
  transition:
    background 120ms,
    color 120ms,
    border-color 120ms;
}
.sys-icon-btn:hover {
  background: var(--yz-hover);
  color: var(--yz-text);
}
.sys-icon-btn.active {
  background: var(--yz-accent-soft);
  border-color: color-mix(in srgb, var(--yz-accent) 30%, transparent);
  color: var(--yz-accent);
}

@media (prefers-reduced-motion: reduce) {
  .sys-popover {
    animation: none;
  }
}
</style>
