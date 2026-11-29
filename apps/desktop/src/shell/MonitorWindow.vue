<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { api, connect, unwrap } from '../api/client'
import { applyAppearance, cachedAppearance, normalizeAppearance } from '../app/appearance'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import TelemetryDashboard, {
  type SystemTelemetry,
  type TelemetryTabId,
} from './TelemetryDashboard.vue'

const HISTORY_LIMIT = 60
const POLL_MS = 1000

const history = ref<SystemTelemetry[]>([])
const activeTab = ref<TelemetryTabId>('overview')
const selectedGpuIndex = ref(0)
const gpuFallbackLabel = ref('CPU')
const alwaysOnTop = ref(false)

let pollTimer: ReturnType<typeof setTimeout> | undefined
let stopSelect: (() => void) | undefined
let stopTheme: (() => void) | undefined
let inflight = false
let disposed = false

function applyTheme(theme: string) {
  const next = theme === 'dark' ? 'dark' : 'light'
  document.documentElement.dataset.theme = next
  document.documentElement.classList.toggle('dark', next === 'dark')
}

async function poll() {
  if (disposed || inflight) return
  inflight = true
  try {
    const result = await api().GET('/api/v1/system/telemetry')
    if (result.data && !disposed) {
      const next = [...history.value, result.data]
      if (next.length > HISTORY_LIMIT) next.splice(0, next.length - HISTORY_LIMIT)
      history.value = next
    }
  } catch {
    /* Backend restarting; retry next cycle. */
  } finally {
    inflight = false
    if (!disposed) pollTimer = setTimeout(() => void poll(), POLL_MS)
  }
}

async function toggleAlwaysOnTop() {
  const next = !alwaysOnTop.value
  const applied = await window.yzpt?.monitor?.setAlwaysOnTop(next)
  alwaysOnTop.value = applied ?? next
}

function closeWindow() {
  void window.yzpt?.monitor?.closeWindow()
}

onMounted(async () => {
  await connect()
  try {
    const settings = unwrap(await api().GET('/api/v1/settings'))
    applyTheme(settings.theme || 'light')
    await applyAppearance(
      normalizeAppearance(settings.preferences?.appearance ?? cachedAppearance()),
    )
  } catch {
    /* Keep cached appearance. */
  }
  const init = await window.yzpt?.monitor?.takeInit()
  if (init) {
    if (init.tab && ['overview', 'cpu', 'memory', 'gpu'].includes(init.tab)) {
      activeTab.value = init.tab as TelemetryTabId
    }
    if (typeof init.gpuIndex === 'number') selectedGpuIndex.value = init.gpuIndex
    if (init.gpuLabel) gpuFallbackLabel.value = init.gpuLabel
    if (Array.isArray(init.history) && init.history.length) {
      history.value = (init.history as SystemTelemetry[]).slice(-HISTORY_LIMIT)
    }
    alwaysOnTop.value = Boolean(init.alwaysOnTop)
  }
  stopSelect = window.yzpt?.monitor?.onSelect((selection) => {
    if (selection.tab && ['overview', 'cpu', 'memory', 'gpu'].includes(selection.tab)) {
      activeTab.value = selection.tab as TelemetryTabId
    }
    if (typeof selection.gpuIndex === 'number') selectedGpuIndex.value = selection.gpuIndex
    if (selection.gpuLabel) gpuFallbackLabel.value = selection.gpuLabel
  })
  stopTheme = window.yzpt?.monitor?.onThemeChange((theme) => {
    applyTheme(theme)
  })
  void poll()
})

onUnmounted(() => {
  disposed = true
  clearTimeout(pollTimer)
  stopSelect?.()
  stopTheme?.()
})
</script>

<template>
  <main class="monitor-window" data-testid="monitor-window">
    <TelemetryDashboard
      v-model:active-tab="activeTab"
      v-model:selected-gpu-index="selectedGpuIndex"
      :history="history"
      :gpu-fallback-label="gpuFallbackLabel"
      window-mode
    >
      <template #actions>
        <button
          type="button"
          class="sys-win-btn"
          :class="{ active: alwaysOnTop }"
          :aria-pressed="alwaysOnTop"
          :title="alwaysOnTop ? t('sysUnpinTop') : t('sysAlwaysOnTop')"
          :aria-label="alwaysOnTop ? t('sysUnpinTop') : t('sysAlwaysOnTop')"
          @click="void toggleAlwaysOnTop()"
        >
          <Icon name="pin" :size="13" />
        </button>
        <button
          type="button"
          class="sys-win-btn"
          :title="t('close')"
          :aria-label="t('close')"
          @click="closeWindow"
        >
          <Icon name="dismiss" :size="13" />
        </button>
      </template>
    </TelemetryDashboard>
  </main>
</template>

<style scoped>
.monitor-window {
  height: 100vh;
  width: 100vw;
  display: flex;
  flex-direction: column;
  background: var(--yz-panel);
  border: 1px solid var(--yz-border-strong);
  box-sizing: border-box;
  overflow: hidden;
}
.sys-win-btn {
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
.sys-win-btn:hover {
  background: var(--yz-hover);
  color: var(--yz-text);
}
.sys-win-btn.active {
  background: var(--yz-accent-soft);
  border-color: color-mix(in srgb, var(--yz-accent) 30%, transparent);
  color: var(--yz-accent);
}
</style>
