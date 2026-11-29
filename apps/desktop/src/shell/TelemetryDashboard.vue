<script setup lang="ts">
import { computed, watch } from 'vue'
import type { components } from '../api/schema'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import TelemetryChart, { type TelemetrySeries } from './TelemetryChart.vue'
import {
  clampPercent,
  formatBytes,
  formatBytesCompact,
  formatFreq,
  formatRate,
  formatUptime,
  loadLevel,
  tempLevel,
  type MetricPillId,
  type TelemetryTabId,
} from './telemetry'

export type SystemTelemetry = components['schemas']['SystemTelemetry']
export type { TelemetryTabId }

const HISTORY_LIMIT = 60
const RING_RADIUS = 20
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS

const props = withDefaults(
  defineProps<{
    history: SystemTelemetry[]
    activeTab: TelemetryTabId
    selectedGpuIndex: number
    hoveredPill?: MetricPillId | null
    gpuFallbackLabel?: string
    draggableHeader?: boolean
    windowMode?: boolean
  }>(),
  {
    hoveredPill: null,
    gpuFallbackLabel: 'CPU',
    draggableHeader: false,
    windowMode: false,
  },
)

const emit = defineEmits<{
  'update:activeTab': [tab: TelemetryTabId]
  'update:selectedGpuIndex': [index: number]
  headerPointerDown: [event: PointerEvent]
}>()

const latest = computed(() => props.history.at(-1) ?? null)
const timestamps = computed(() => props.history.map((item) => item.timestamp))

const gpus = computed(() => latest.value?.gpus ?? [])
const activeGpu = computed(() => gpus.value[props.selectedGpuIndex] ?? gpus.value[0] ?? null)
const hasGpu = computed(() => gpus.value.length > 0)
const perCore = computed(() => latest.value?.cpu.per_core ?? [])

watch(gpus, (list) => {
  if (props.selectedGpuIndex >= list.length) emit('update:selectedGpuIndex', 0)
})

const cpuValues = computed(() => props.history.map((item) => item.cpu.percent))
const memValues = computed(() => props.history.map((item) => item.memory.percent))
const swapValues = computed(() => props.history.map((item) => item.memory.swap_percent))
const gpuCoreValues = computed(() =>
  props.history.map((item) => {
    const list = item.gpus ?? []
    const dev = list[props.selectedGpuIndex] ?? list[0]
    return dev ? dev.utilization_percent : 0
  }),
)
const gpuVramValues = computed(() =>
  props.history.map((item) => {
    const list = item.gpus ?? []
    const dev = list[props.selectedGpuIndex] ?? list[0]
    return dev ? dev.memory_percent : 0
  }),
)

const cpuPct = computed(() => latest.value?.cpu.percent ?? 0)
const memPct = computed(() => latest.value?.memory.percent ?? 0)
const gpuPct = computed(() => activeGpu.value?.utilization_percent ?? 0)

const cpuLevel = computed(() => loadLevel(cpuPct.value))
const memLevel = computed(() => loadLevel(memPct.value))
const gpuLevel = computed(() => loadLevel(gpuPct.value))
const gpuTempLevel = computed(() => tempLevel(activeGpu.value?.temperature_c))

const overviewSeries = computed<TelemetrySeries[]>(() => {
  const list: TelemetrySeries[] = [
    {
      id: 'cpu',
      label: t('sysCpu'),
      values: cpuValues.value,
      color: 'var(--yz-tm-cpu)',
      fill: true,
    },
    {
      id: 'mem',
      label: t('sysMemory'),
      values: memValues.value,
      color: 'var(--yz-tm-mem)',
      fill: true,
      formatValue: (idx, val) => {
        const snap = props.history[idx]
        return snap ? `${val.toFixed(0)}% · ${formatBytesCompact(snap.memory.used_bytes)}` : `${val.toFixed(0)}%`
      },
    },
  ]
  if (hasGpu.value) {
    list.push({
      id: 'gpu',
      label: t('sysGpu'),
      values: gpuCoreValues.value,
      color: 'var(--yz-tm-gpu)',
      fill: true,
      formatValue: (idx, val) => {
        const list = props.history[idx]?.gpus ?? []
        const dev = list[props.selectedGpuIndex] ?? list[0]
        return dev ? `${val.toFixed(0)}% · ${formatBytesCompact(dev.memory_used_bytes)}` : `${val.toFixed(0)}%`
      },
    })
  }
  return list
})

const cpuDetailSeries = computed<TelemetrySeries[]>(() => [
  {
    id: 'cpu-only',
    label: t('sysCpu'),
    values: cpuValues.value,
    color: 'var(--yz-tm-cpu)',
    fill: true,
  },
])

const memoryDetailSeries = computed<TelemetrySeries[]>(() => {
  const list: TelemetrySeries[] = [
    {
      id: 'mem-only',
      label: t('sysMemory'),
      values: memValues.value,
      color: 'var(--yz-tm-mem)',
      fill: true,
      formatValue: (idx, val) => {
        const snap = props.history[idx]
        return snap ? `${formatBytes(snap.memory.used_bytes)} (${val.toFixed(1)}%)` : `${val.toFixed(1)}%`
      },
    },
  ]
  if ((latest.value?.memory.swap_total_bytes ?? 0) > 0) {
    list.push({
      id: 'swap',
      label: t('sysSwap'),
      values: swapValues.value,
      color: 'var(--yz-tm-vram)',
      fill: false,
      dashed: true,
    })
  }
  return list
})

const gpuDetailSeries = computed<TelemetrySeries[]>(() => [
  {
    id: 'gpu-core',
    label: t('sysGpu'),
    values: gpuCoreValues.value,
    color: 'var(--yz-tm-gpu)',
    fill: true,
  },
  {
    id: 'gpu-vram',
    label: t('sysVram'),
    values: gpuVramValues.value,
    color: 'var(--yz-tm-vram)',
    fill: true,
    formatValue: (idx, val) => {
      const list = props.history[idx]?.gpus ?? []
      const dev = list[props.selectedGpuIndex] ?? list[0]
      return dev ? `${formatBytes(dev.memory_used_bytes)} (${val.toFixed(0)}%)` : `${val.toFixed(0)}%`
    },
  },
])

const memSegments = computed(() => {
  const mem = latest.value?.memory
  if (!mem || mem.total_bytes <= 0) return { app: 0, other: 0 }
  const appBytes = Math.min(mem.app_rss_bytes, mem.used_bytes)
  const otherBytes = Math.max(0, mem.used_bytes - appBytes)
  return {
    app: (appBytes / mem.total_bytes) * 100,
    other: (otherBytes / mem.total_bytes) * 100,
  }
})

const coreColumns = computed(() => {
  const count = perCore.value.length
  if (count <= 8) return 4
  return 8
})

const powerPercent = computed(() => {
  const dev = activeGpu.value
  if (!dev || dev.power_w === null || dev.power_w === undefined || !dev.power_limit_w) return 0
  return clampPercent((dev.power_w / dev.power_limit_w) * 100)
})

function ringOffset(pct: number): number {
  return RING_CIRCUMFERENCE * (1 - clampPercent(pct) / 100)
}

function setTab(tab: TelemetryTabId) {
  emit('update:activeTab', tab)
}
</script>

<template>
  <div class="sys-dash" :class="{ 'window-mode': windowMode }">
    <header
      class="sys-pop-head"
      :class="{ draggable: draggableHeader, 'os-drag': windowMode }"
      @pointerdown="emit('headerPointerDown', $event)"
    >
      <div class="sys-head-left">
        <span v-if="draggableHeader || windowMode" class="sys-drag-grip" aria-hidden="true">
          <i /><i /><i /><i /><i /><i />
        </span>
        <div class="y-segmented sm sys-tabs" role="tablist">
          <button
            v-for="tab in (['overview', 'cpu', 'memory', 'gpu'] as TelemetryTabId[])"
            :key="tab"
            type="button"
            role="tab"
            class="y-segment"
            :aria-selected="activeTab === tab"
            :data-state="activeTab === tab ? 'on' : 'off'"
            @click="setTab(tab)"
          >
            {{
              tab === 'overview'
                ? t('sysOverview')
                : tab === 'cpu'
                  ? t('sysCpu')
                  : tab === 'memory'
                    ? t('sysMemory')
                    : t('sysGpu')
            }}
          </button>
        </div>
      </div>
      <div class="sys-pop-actions">
        <span class="sys-live-chip">
          <i class="sys-live-dot" />
          <span>{{ t('sysLive') }}</span>
          <span class="mono">1s</span>
        </span>
        <slot name="actions" />
      </div>
    </header>

    <div v-if="!latest" class="sys-loading">
      <span class="spinner small" />
      <span>{{ t('sysSampling') }}</span>
    </div>

    <!-- OVERVIEW TAB -->
    <div v-else-if="activeTab === 'overview'" class="sys-pop-body">
      <div class="sys-ring-grid">
        <!-- CPU Ring Card -->
        <button
          type="button"
          class="sys-ring-card"
          :class="{ highlighted: hoveredPill === 'cpu' }"
          @click="setTab('cpu')"
        >
          <div class="sys-ring-wrap">
            <svg class="sys-ring" viewBox="0 0 48 48">
              <circle class="sys-ring-track" cx="24" cy="24" :r="RING_RADIUS" />
              <circle
                class="sys-ring-fill"
                :class="cpuLevel"
                cx="24"
                cy="24"
                :r="RING_RADIUS"
                :style="{
                  '--ring-color': 'var(--yz-tm-cpu)',
                  strokeDasharray: RING_CIRCUMFERENCE,
                  strokeDashoffset: ringOffset(cpuPct),
                }"
              />
            </svg>
            <span class="sys-ring-num mono">{{ Math.round(cpuPct) }}%</span>
          </div>
          <div class="sys-ring-meta">
            <span class="sys-ring-title">{{ t('sysCpu') }}</span>
            <span class="sys-ring-sub mono">{{ formatFreq(latest.cpu.freq_mhz) }}</span>
            <span class="sys-ring-sub mono"
              >{{ latest.cpu.physical_cores }}C / {{ latest.cpu.logical_cores }}T</span
            >
          </div>
        </button>

        <!-- Memory Ring Card -->
        <button
          type="button"
          class="sys-ring-card"
          :class="{ highlighted: hoveredPill === 'memory' }"
          @click="setTab('memory')"
        >
          <div class="sys-ring-wrap">
            <svg class="sys-ring" viewBox="0 0 48 48">
              <circle class="sys-ring-track" cx="24" cy="24" :r="RING_RADIUS" />
              <circle
                class="sys-ring-fill"
                :class="memLevel"
                cx="24"
                cy="24"
                :r="RING_RADIUS"
                :style="{
                  '--ring-color': 'var(--yz-tm-mem)',
                  strokeDasharray: RING_CIRCUMFERENCE,
                  strokeDashoffset: ringOffset(memPct),
                }"
              />
            </svg>
            <span class="sys-ring-num mono">{{ Math.round(memPct) }}%</span>
          </div>
          <div class="sys-ring-meta">
            <span class="sys-ring-title">{{ t('sysMemory') }}</span>
            <span class="sys-ring-sub mono">{{ formatBytesCompact(latest.memory.used_bytes) }}</span>
            <span class="sys-ring-sub mono">/ {{ formatBytesCompact(latest.memory.total_bytes) }}</span>
          </div>
        </button>

        <!-- GPU Ring Card -->
        <button
          type="button"
          class="sys-ring-card"
          :class="{ highlighted: hoveredPill === 'gpu' }"
          @click="setTab('gpu')"
        >
          <div class="sys-ring-wrap">
            <svg class="sys-ring" viewBox="0 0 48 48">
              <circle class="sys-ring-track" cx="24" cy="24" :r="RING_RADIUS" />
              <circle
                class="sys-ring-fill"
                :class="hasGpu ? gpuLevel : ''"
                cx="24"
                cy="24"
                :r="RING_RADIUS"
                :style="{
                  '--ring-color': 'var(--yz-tm-gpu)',
                  strokeDasharray: RING_CIRCUMFERENCE,
                  strokeDashoffset: ringOffset(hasGpu ? gpuPct : 0),
                }"
              />
            </svg>
            <span class="sys-ring-num mono">{{ activeGpu ? `${Math.round(gpuPct)}%` : '—' }}</span>
          </div>
          <div class="sys-ring-meta">
            <span class="sys-ring-title">{{ t('sysGpu') }}</span>
            <template v-if="activeGpu">
              <span class="sys-ring-sub mono">
                {{ formatBytesCompact(activeGpu.memory_used_bytes) }}/{{
                  formatBytesCompact(activeGpu.memory_total_bytes)
                }}
              </span>
              <span class="sys-ring-sub mono" :class="gpuTempLevel">
                {{
                  activeGpu.temperature_c !== null && activeGpu.temperature_c !== undefined
                    ? `${Math.round(activeGpu.temperature_c)}°C`
                    : '—'
                }}
                <template v-if="activeGpu.power_w !== null && activeGpu.power_w !== undefined">
                  · {{ Math.round(activeGpu.power_w) }}W
                </template>
              </span>
            </template>
            <span v-else class="sys-ring-sub">{{ t('sysCpu') }}</span>
          </div>
        </button>
      </div>

      <div class="sys-chart-card">
        <TelemetryChart
          :series="overviewSeries"
          :timestamps="timestamps"
          :capacity="HISTORY_LIMIT"
          :height="122"
        />
      </div>

      <div class="sys-vitals-bar">
        <div class="sys-vital">
          <span>{{ t('sysAppUsage') }}</span>
          <strong class="mono">{{ formatBytes(latest.memory.app_rss_bytes) }}</strong>
        </div>
        <div class="sys-vital">
          <span>{{ t('sysDiskIo') }}</span>
          <strong class="mono">
            {{ t('sysRead') }} {{ formatRate(latest.disk.read_bytes_per_sec) }} · {{ t('sysWrite') }}
            {{ formatRate(latest.disk.write_bytes_per_sec) }}
          </strong>
        </div>
        <div class="sys-vital">
          <span>{{ t('sysDiskFree') }} ({{ latest.disk.mount }})</span>
          <strong class="mono">
            {{ formatBytes(Math.max(0, latest.disk.total_bytes - latest.disk.used_bytes)) }}
          </strong>
        </div>
        <div class="sys-vital">
          <span>{{ t('sysUptime') }}</span>
          <strong class="mono">{{ formatUptime(latest.uptime_seconds) }}</strong>
        </div>
      </div>
    </div>

    <!-- CPU TAB -->
    <div v-else-if="activeTab === 'cpu'" class="sys-pop-body">
      <div class="sys-hw-head">
        <div class="sys-hw-name" :title="latest.cpu.model">{{ latest.cpu.model }}</div>
        <span class="sys-hw-hero mono" :class="cpuLevel">{{ cpuPct.toFixed(1) }}%</span>
      </div>

      <div class="sys-chart-card">
        <TelemetryChart
          :series="cpuDetailSeries"
          :timestamps="timestamps"
          :capacity="HISTORY_LIMIT"
          :height="112"
          show-stats
        />
      </div>

      <div v-if="perCore.length" class="sys-section">
        <div class="sys-section-head">
          <span>{{ t('sysPerCore') }}</span>
          <span class="mono">{{ latest.cpu.physical_cores }}C · {{ latest.cpu.logical_cores }}T</span>
        </div>
        <div class="sys-core-grid" :style="{ '--core-cols': coreColumns }">
          <div
            v-for="(val, idx) in perCore"
            :key="idx"
            class="sys-core-cell"
            :class="loadLevel(val)"
          >
            <div class="sys-core-top mono">
              <span>#{{ idx }}</span>
              <b>{{ Math.round(val) }}%</b>
            </div>
            <div class="sys-meter">
              <i :style="{ width: `${clampPercent(val)}%` }" />
            </div>
          </div>
        </div>
      </div>

      <div class="sys-stat-grid">
        <div class="sys-stat-tile">
          <span>{{ t('sysFrequency') }}</span>
          <strong class="mono">{{ formatFreq(latest.cpu.freq_mhz) }}</strong>
        </div>
        <div class="sys-stat-tile">
          <span>{{ t('sysCores') }} / {{ t('sysThreads') }}</span>
          <strong class="mono">{{ latest.cpu.physical_cores }} / {{ latest.cpu.logical_cores }}</strong>
        </div>
        <div class="sys-stat-tile">
          <span>{{ t('sysAppUsage') }}</span>
          <strong class="mono">{{ latest.cpu.app_percent.toFixed(1) }}%</strong>
        </div>
        <div class="sys-stat-tile">
          <span>{{ t('sysUptime') }}</span>
          <strong class="mono">{{ formatUptime(latest.uptime_seconds) }}</strong>
        </div>
      </div>
    </div>

    <!-- MEMORY TAB -->
    <div v-else-if="activeTab === 'memory'" class="sys-pop-body">
      <div class="sys-hw-head">
        <div class="sys-hw-name mono">
          {{ formatBytes(latest.memory.used_bytes) }} / {{ formatBytes(latest.memory.total_bytes) }}
        </div>
        <span class="sys-hw-hero mono" :class="memLevel">{{ memPct.toFixed(1) }}%</span>
      </div>

      <div class="sys-mem-compose">
        <div class="sys-compose-track">
          <i class="seg-app" :style="{ width: `${memSegments.app}%` }" />
          <i class="seg-other" :style="{ width: `${memSegments.other}%` }" />
        </div>
        <div class="sys-compose-legend">
          <span class="sys-compose-item">
            <i class="dot-app" />{{ t('sysAppUsage') }}
            <b class="mono">{{ formatBytes(latest.memory.app_rss_bytes) }}</b>
          </span>
          <span class="sys-compose-item">
            <i class="dot-other" />{{ t('sysOtherUsed') }}
            <b class="mono">
              {{ formatBytes(Math.max(0, latest.memory.used_bytes - latest.memory.app_rss_bytes)) }}
            </b>
          </span>
          <span class="sys-compose-item">
            <i class="dot-free" />{{ t('sysAvailable') }}
            <b class="mono">{{ formatBytes(latest.memory.available_bytes) }}</b>
          </span>
        </div>
      </div>

      <div class="sys-chart-card">
        <TelemetryChart
          :series="memoryDetailSeries"
          :timestamps="timestamps"
          :capacity="HISTORY_LIMIT"
          :height="118"
          show-stats
        />
      </div>

      <div class="sys-stat-grid">
        <div class="sys-stat-tile">
          <span>{{ t('sysUsed') }}</span>
          <strong class="mono">{{ formatBytes(latest.memory.used_bytes) }}</strong>
        </div>
        <div class="sys-stat-tile">
          <span>{{ t('sysAvailable') }}</span>
          <strong class="mono">{{ formatBytes(latest.memory.available_bytes) }}</strong>
        </div>
        <div class="sys-stat-tile">
          <span>{{ t('sysSwap') }}</span>
          <strong class="mono">
            {{ formatBytes(latest.memory.swap_used_bytes) }} /
            {{ formatBytes(latest.memory.swap_total_bytes) }}
          </strong>
        </div>
        <div class="sys-stat-tile">
          <span>{{ t('sysDiskFree') }} ({{ latest.disk.mount }})</span>
          <strong class="mono">
            {{ formatBytes(Math.max(0, latest.disk.total_bytes - latest.disk.used_bytes)) }}
          </strong>
        </div>
      </div>
    </div>

    <!-- GPU TAB -->
    <div v-else class="sys-pop-body">
      <template v-if="activeGpu">
        <div v-if="gpus.length > 1" class="sys-gpu-picker">
          <button
            v-for="(dev, idx) in gpus"
            :key="dev.index"
            type="button"
            class="sys-gpu-chip"
            :class="{ selected: idx === selectedGpuIndex }"
            @click="emit('update:selectedGpuIndex', idx)"
          >
            GPU {{ dev.index }}
          </button>
        </div>

        <div class="sys-hw-head">
          <div class="sys-hw-stack">
            <div class="sys-hw-name" :title="activeGpu.name">{{ activeGpu.name }}</div>
            <div class="sys-hw-badges">
              <span class="sys-badge" :class="latest.cuda_available ? 'ok' : 'neutral'">
                {{ latest.cuda_available ? t('sysCudaReady') : t('sysCudaUnavailable') }}
              </span>
              <span v-if="activeGpu.driver" class="sys-badge neutral mono">
                {{ t('sysDriver') }} {{ activeGpu.driver }}
              </span>
            </div>
          </div>
          <span class="sys-hw-hero mono" :class="gpuLevel">{{ gpuPct.toFixed(0) }}%</span>
        </div>

        <div class="sys-chart-card">
          <TelemetryChart
            :series="gpuDetailSeries"
            :timestamps="timestamps"
            :capacity="HISTORY_LIMIT"
            :height="112"
          />
        </div>

        <div class="sys-vram-bar">
          <div class="sys-section-head">
            <span>{{ t('sysVram') }}</span>
            <span class="mono">
              {{ formatBytes(activeGpu.memory_used_bytes) }} /
              {{ formatBytes(activeGpu.memory_total_bytes) }} ({{ activeGpu.memory_percent.toFixed(1) }}%)
            </span>
          </div>
          <div class="sys-meter lg vram">
            <i :style="{ width: `${clampPercent(activeGpu.memory_percent)}%` }" />
          </div>
        </div>

        <div class="sys-stat-grid">
          <div class="sys-stat-tile" :class="gpuTempLevel">
            <span>{{ t('sysTemperature') }}</span>
            <strong class="mono">
              {{
                activeGpu.temperature_c !== null && activeGpu.temperature_c !== undefined
                  ? `${Math.round(activeGpu.temperature_c)} °C`
                  : '—'
              }}
            </strong>
            <div
              v-if="activeGpu.temperature_c !== null && activeGpu.temperature_c !== undefined"
              class="sys-meter"
            >
              <i :style="{ width: `${clampPercent(activeGpu.temperature_c)}%` }" />
            </div>
          </div>
          <div class="sys-stat-tile">
            <span>{{ t('sysPower') }}</span>
            <strong class="mono">
              <template v-if="activeGpu.power_w !== null && activeGpu.power_w !== undefined">
                {{ activeGpu.power_w.toFixed(0) }}W
                <small v-if="activeGpu.power_limit_w">/ {{ activeGpu.power_limit_w.toFixed(0) }}W</small>
              </template>
              <template v-else>—</template>
            </strong>
            <div v-if="activeGpu.power_limit_w" class="sys-meter power">
              <i :style="{ width: `${powerPercent}%` }" />
            </div>
          </div>
          <div class="sys-stat-tile">
            <span>{{ t('sysCoreClock') }}</span>
            <strong class="mono">
              {{ activeGpu.clock_mhz ? `${activeGpu.clock_mhz} MHz` : '—' }}
            </strong>
            <small v-if="activeGpu.memory_clock_mhz" class="mono">
              {{ t('sysMemClock') }} {{ activeGpu.memory_clock_mhz }} MHz
            </small>
          </div>
          <div class="sys-stat-tile">
            <span>{{ t('sysFan') }} / {{ t('sysMemController') }}</span>
            <strong class="mono">
              {{
                activeGpu.fan_percent !== null && activeGpu.fan_percent !== undefined
                  ? `${Math.round(activeGpu.fan_percent)}%`
                  : '—'
              }}
              <small
                v-if="
                  activeGpu.memory_utilization_percent !== null &&
                  activeGpu.memory_utilization_percent !== undefined
                "
              >
                · {{ Math.round(activeGpu.memory_utilization_percent) }}%
              </small>
            </strong>
          </div>
        </div>
      </template>

      <div v-else class="sys-empty-gpu">
        <Icon name="flash" :size="22" />
        <strong>{{ t('sysNoGpu') }}</strong>
        <span class="sys-badge neutral mono">{{ gpuFallbackLabel || t('sysCpu') }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.sys-dash {
  --yz-tm-cpu: var(--yz-info);
  --yz-tm-mem: var(--yz-accent);
  --yz-tm-gpu: #7357d6;
  --yz-tm-vram: #0d9488;
  display: flex;
  flex-direction: column;
  background: var(--yz-panel);
  color: var(--yz-text);
  font-size: 12px;
}
:global(:root[data-theme='dark']) .sys-dash {
  --yz-tm-gpu: #a78bfa;
  --yz-tm-vram: #2dd4bf;
}
.sys-dash.window-mode {
  height: 100%;
  min-height: 0;
}
.sys-pop-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 10px 9px 12px;
  background: var(--yz-subtle);
  border-bottom: 1px solid var(--yz-border);
  user-select: none;
  flex-shrink: 0;
}
.sys-pop-head.draggable {
  cursor: move;
  touch-action: none;
}
.sys-pop-head.os-drag {
  -webkit-app-region: drag;
  cursor: default;
}
.sys-pop-head.os-drag :deep(button),
.sys-pop-head.os-drag .sys-tabs {
  -webkit-app-region: no-drag;
}
.sys-head-left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.sys-drag-grip {
  display: grid;
  grid-template-columns: repeat(2, 3px);
  gap: 2.5px;
  padding: 2px 1px;
  opacity: 0.45;
  flex-shrink: 0;
}
.sys-drag-grip i {
  display: block;
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--yz-muted);
}
.sys-tabs {
  flex-shrink: 0;
}
.sys-pop-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.sys-live-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
  font-size: 10.5px;
  font-weight: 600;
  margin-right: 2px;
}
.sys-live-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--yz-accent);
  box-shadow: 0 0 0 0 color-mix(in srgb, var(--yz-accent) 45%, transparent);
  animation: sys-pulse 2s infinite;
}
@keyframes sys-pulse {
  0% {
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--yz-accent) 45%, transparent);
  }
  70% {
    box-shadow: 0 0 0 5px transparent;
  }
  100% {
    box-shadow: 0 0 0 0 transparent;
  }
}

.sys-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 32px 16px;
  color: var(--yz-muted);
}

.sys-pop-body {
  display: flex;
  flex-direction: column;
  gap: 11px;
  padding: 12px;
  overflow: auto;
  flex: 1;
  min-height: 0;
}

/* ---------- Overview radial ring cards ---------- */
.sys-ring-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.sys-ring-card {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
  color: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    border-color 140ms var(--yz-ease),
    background 140ms var(--yz-ease),
    transform 140ms var(--yz-ease);
}
.sys-ring-card:hover,
.sys-ring-card.highlighted {
  background: var(--yz-hover);
  border-color: var(--yz-border-strong);
  transform: translateY(-1px);
}
.sys-ring-wrap {
  position: relative;
  width: 46px;
  height: 46px;
  flex-shrink: 0;
}
.sys-ring {
  width: 46px;
  height: 46px;
  transform: rotate(-90deg);
}
.sys-ring-track {
  fill: none;
  stroke: var(--yz-border);
  stroke-width: 3.6;
}
.sys-ring-fill {
  fill: none;
  stroke: var(--ring-color);
  stroke-width: 3.6;
  stroke-linecap: round;
  transition:
    stroke-dashoffset 320ms var(--yz-ease),
    stroke 200ms var(--yz-ease);
}
.sys-ring-fill.warn {
  stroke: var(--yz-warning);
}
.sys-ring-fill.high {
  stroke: var(--yz-danger);
}
.sys-ring-num {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;
  color: var(--yz-text);
  font-variant-numeric: tabular-nums;
}
.sys-ring-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 1px;
}
.sys-ring-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--yz-text);
}
.sys-ring-sub {
  font-size: 10.5px;
  color: var(--yz-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
}
.sys-ring-sub.warn {
  color: var(--yz-warning);
}
.sys-ring-sub.high {
  color: var(--yz-danger);
}

/* ---------- Chart container ---------- */
.sys-chart-card {
  padding: 10px 11px 8px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
}

/* ---------- Vitals bar ---------- */
.sys-vitals-bar {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 10px;
  padding: 8px 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
}
.sys-vital {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
  font-size: 11px;
  color: var(--yz-muted);
}
.sys-vital span {
  white-space: nowrap;
  flex-shrink: 0;
}
.sys-vital strong {
  color: var(--yz-text);
  font-weight: 600;
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
}

/* ---------- Detail headers & badges ---------- */
.sys-hw-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.sys-hw-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.sys-hw-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--yz-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sys-hw-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.sys-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: var(--yz-radius-sm);
  font-size: 10.5px;
  font-weight: 600;
}
.sys-badge.ok {
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.sys-badge.neutral {
  background: var(--yz-hover);
  color: var(--yz-muted);
}
.sys-hw-hero {
  font-size: 20px;
  font-weight: 700;
  line-height: 1;
  color: var(--yz-text);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}
.sys-hw-hero.warn {
  color: var(--yz-warning);
}
.sys-hw-hero.high {
  color: var(--yz-danger);
}

/* ---------- Per-core matrix ---------- */
.sys-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sys-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--yz-muted);
  font-variant-numeric: tabular-nums;
}
.sys-core-grid {
  display: grid;
  grid-template-columns: repeat(var(--core-cols, 8), minmax(0, 1fr));
  gap: 5px;
}
.sys-core-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 4px 5px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.sys-core-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 9.5px;
  color: var(--yz-faint);
  font-variant-numeric: tabular-nums;
}
.sys-core-top b {
  color: var(--yz-text);
  font-weight: 600;
}
.sys-core-cell.warn .sys-core-top b {
  color: var(--yz-warning);
}
.sys-core-cell.high .sys-core-top b {
  color: var(--yz-danger);
}

/* ---------- Meters ---------- */
.sys-meter {
  height: 3.5px;
  border-radius: 999px;
  background: var(--yz-hover);
  overflow: hidden;
}
.sys-meter.lg {
  height: 6px;
}
.sys-meter i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--yz-tm-cpu);
  transition: width 240ms var(--yz-ease);
}
.sys-core-cell.warn .sys-meter i,
.sys-stat-tile.warn .sys-meter i {
  background: var(--yz-warning);
}
.sys-core-cell.high .sys-meter i,
.sys-stat-tile.high .sys-meter i {
  background: var(--yz-danger);
}
.sys-meter.vram i {
  background: linear-gradient(90deg, var(--yz-tm-gpu), var(--yz-tm-vram));
}
.sys-meter.power i {
  background: var(--yz-tm-gpu);
}

/* ---------- Memory composition bar ---------- */
.sys-mem-compose {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 9px 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
}
.sys-compose-track {
  display: flex;
  height: 8px;
  border-radius: 999px;
  background: var(--yz-hover);
  overflow: hidden;
  gap: 1px;
}
.sys-compose-track .seg-app {
  background: var(--yz-tm-mem);
  transition: width 280ms var(--yz-ease);
}
.sys-compose-track .seg-other {
  background: var(--yz-tm-cpu);
  transition: width 280ms var(--yz-ease);
}
.sys-compose-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  font-size: 11px;
  color: var(--yz-muted);
}
.sys-compose-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.sys-compose-item b {
  color: var(--yz-text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.sys-compose-item i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.dot-app {
  background: var(--yz-tm-mem);
}
.dot-other {
  background: var(--yz-tm-cpu);
}
.dot-free {
  background: var(--yz-border-strong);
}

/* ---------- Stat tiles ---------- */
.sys-stat-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}
.sys-stat-tile {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
}
.sys-stat-tile span {
  font-size: 10.5px;
  color: var(--yz-muted);
}
.sys-stat-tile strong {
  font-size: 13px;
  font-weight: 600;
  color: var(--yz-text);
  font-variant-numeric: tabular-nums;
}
.sys-stat-tile strong small,
.sys-stat-tile > small {
  font-size: 10.5px;
  font-weight: 400;
  color: var(--yz-faint);
}
.sys-stat-tile.warn strong {
  color: var(--yz-warning);
}
.sys-stat-tile.high strong {
  color: var(--yz-danger);
}

/* ---------- GPU extras ---------- */
.sys-vram-bar {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.sys-gpu-picker {
  display: flex;
  gap: 5px;
}
.sys-gpu-chip {
  padding: 2px 8px;
  border: 1px solid var(--yz-border);
  border-radius: 999px;
  background: var(--yz-subtle);
  color: var(--yz-muted);
  font-size: 11px;
  cursor: pointer;
}
.sys-gpu-chip.selected {
  background: var(--yz-accent-soft);
  border-color: color-mix(in srgb, var(--yz-accent) 35%, transparent);
  color: var(--yz-accent);
  font-weight: 600;
}
.sys-empty-gpu {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 28px 16px;
  color: var(--yz-muted);
}
.sys-empty-gpu strong {
  color: var(--yz-text);
  font-weight: 600;
}

:root[data-motion='reduced'] .sys-live-dot,
:root[data-motion='reduced'] .sys-ring-fill,
:root[data-motion='reduced'] .sys-meter i {
  animation: none;
  transition: none;
}
</style>
