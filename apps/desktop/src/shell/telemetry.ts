/** Pure formatting and monotone cubic spline chart utilities for real-time system telemetry. */

export interface ChartPoint {
  x: number
  y: number
}

export type LoadLevel = 'normal' | 'warn' | 'high'
export type MetricPillId = 'cpu' | 'memory' | 'gpu'
export type TelemetryTabId = 'overview' | MetricPillId

export interface MonitorPopoverState {
  hovered: boolean
  hoveredPill: MetricPillId | null
  clickedOpen: boolean
  clickedTab: MetricPillId | null
  pinned: boolean
  activeTab: TelemetryTabId
}

export function createMonitorPopoverState(): MonitorPopoverState {
  return {
    hovered: false,
    hoveredPill: null,
    clickedOpen: false,
    clickedTab: null,
    pinned: false,
    activeTab: 'overview',
  }
}

export function isMonitorPopoverOpen(state: MonitorPopoverState, detached: boolean): boolean {
  return !detached && (state.hovered || state.clickedOpen || state.pinned)
}

export function hoverMonitorPill(
  state: MonitorPopoverState,
  pill: MetricPillId,
  detached: boolean,
): MonitorPopoverState {
  if (detached) return { ...state, hoveredPill: pill }
  return {
    ...state,
    hoveredPill: pill,
    activeTab: pill,
    clickedTab: state.clickedTab === pill ? state.clickedTab : null,
  }
}

export function leaveMonitorPill(
  state: MonitorPopoverState,
  pill: MetricPillId,
): MonitorPopoverState {
  if (state.hoveredPill !== pill) return state
  return { ...state, hoveredPill: null }
}

export function clickMonitorPill(
  state: MonitorPopoverState,
  pill: MetricPillId,
  detached: boolean,
): MonitorPopoverState {
  if (detached || state.pinned) {
    return { ...state, activeTab: pill }
  }
  if (state.clickedOpen && state.clickedTab === pill) {
    return { ...state, clickedOpen: false, clickedTab: null, hovered: false }
  }
  return { ...state, activeTab: pill, clickedOpen: true, clickedTab: pill }
}

export function selectMonitorTab(
  state: MonitorPopoverState,
  tab: TelemetryTabId,
): MonitorPopoverState {
  return { ...state, activeTab: tab, clickedTab: null }
}

export function toggleMonitorPin(state: MonitorPopoverState): MonitorPopoverState {
  return { ...state, pinned: !state.pinned, clickedOpen: false, clickedTab: null }
}

export function dismissMonitorPopover(
  state: MonitorPopoverState,
  force = false,
): MonitorPopoverState {
  if (!force && state.pinned) return state
  return {
    ...state,
    pinned: force ? false : state.pinned,
    clickedOpen: false,
    clickedTab: null,
    hovered: false,
  }
}

export function loadLevel(percent: number): LoadLevel {
  if (percent >= 85) return 'high'
  if (percent >= 65) return 'warn'
  return 'normal'
}

export function tempLevel(celsius: number | null | undefined): LoadLevel {
  if (celsius === null || celsius === undefined) return 'normal'
  if (celsius >= 82) return 'high'
  if (celsius >= 70) return 'warn'
  return 'normal'
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let idx = 0
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024
    idx += 1
  }
  const digits = idx <= 1 ? 0 : value >= 100 ? 0 : 1
  return `${value.toFixed(digits)} ${units[idx]}`
}

export function formatBytesCompact(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0M'
  const gib = bytes / 1024 ** 3
  if (gib >= 1) return `${gib >= 100 ? gib.toFixed(0) : gib.toFixed(1)}G`
  const mib = bytes / 1024 ** 2
  return `${Math.round(mib)}M`
}

export function formatRate(bytesPerSec: number): string {
  if (!Number.isFinite(bytesPerSec) || bytesPerSec < 1) return '0 B/s'
  const units = ['B/s', 'KB/s', 'MB/s', 'GB/s']
  let value = bytesPerSec
  let idx = 0
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024
    idx += 1
  }
  const digits = idx === 0 ? 0 : value >= 100 ? 0 : 1
  return `${value.toFixed(digits)} ${units[idx]}`
}

export function formatFreq(mhz: number | null | undefined): string {
  if (mhz === null || mhz === undefined || !Number.isFinite(mhz) || mhz <= 0) return '—'
  if (mhz >= 1000) return `${(mhz / 1000).toFixed(2)} GHz`
  return `${Math.round(mhz)} MHz`
}

export function formatUptime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 60) return '< 1分'
  const totalMinutes = Math.floor(seconds / 60)
  const days = Math.floor(totalMinutes / 1440)
  const hours = Math.floor((totalMinutes % 1440) / 60)
  const minutes = totalMinutes % 60
  if (days > 0) return `${days}天 ${hours}时`
  if (hours > 0) return `${hours}时 ${minutes}分`
  return `${minutes}分`
}

export function clampPercent(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(100, value))
}

export function seriesStats(values: number[]): { latest: number; avg: number; peak: number } {
  if (!values.length) return { latest: 0, avg: 0, peak: 0 }
  let sum = 0
  let peak = values[0]
  for (const v of values) {
    sum += v
    if (v > peak) peak = v
  }
  return {
    latest: values[values.length - 1],
    avg: Math.round((sum / values.length) * 10) / 10,
    peak: Math.round(peak * 10) / 10,
  }
}

/**
 * Fritsch-Carlson monotone cubic Hermite spline path.
 * Produces smooth curves that strictly preserve local extrema and never overshoot [0, 100].
 */
export function smoothLinePath(points: ChartPoint[]): string {
  const n = points.length
  if (n === 0) return ''
  if (n === 1) return `M${points[0].x.toFixed(1)},${points[0].y.toFixed(1)}`
  if (n === 2) {
    return `M${points[0].x.toFixed(1)},${points[0].y.toFixed(1)}L${points[1].x.toFixed(1)},${points[1].y.toFixed(1)}`
  }

  const dx: number[] = new Array(n - 1)
  const dy: number[] = new Array(n - 1)
  const slopes: number[] = new Array(n - 1)
  for (let i = 0; i < n - 1; i += 1) {
    dx[i] = points[i + 1].x - points[i].x
    dy[i] = points[i + 1].y - points[i].y
    slopes[i] = dx[i] !== 0 ? dy[i] / dx[i] : 0
  }

  const tangents: number[] = new Array(n)
  tangents[0] = slopes[0]
  tangents[n - 1] = slopes[n - 2]
  for (let i = 1; i < n - 1; i += 1) {
    if (slopes[i - 1] * slopes[i] <= 0) {
      tangents[i] = 0
    } else {
      tangents[i] = (slopes[i - 1] + slopes[i]) * 0.5
    }
  }

  for (let i = 0; i < n - 1; i += 1) {
    if (Math.abs(slopes[i]) < 1e-9) {
      tangents[i] = 0
      tangents[i + 1] = 0
      continue
    }
    const alpha = tangents[i] / slopes[i]
    const beta = tangents[i + 1] / slopes[i]
    const norm = Math.hypot(alpha, beta)
    if (norm > 3) {
      const scale = 3 / norm
      tangents[i] = scale * alpha * slopes[i]
      tangents[i + 1] = scale * beta * slopes[i]
    }
  }

  let d = `M${points[0].x.toFixed(1)},${points[0].y.toFixed(1)}`
  for (let i = 0; i < n - 1; i += 1) {
    const step = dx[i] / 3
    const c1x = points[i].x + step
    const c1y = points[i].y + tangents[i] * step
    const c2x = points[i + 1].x - step
    const c2y = points[i + 1].y - tangents[i + 1] * step
    d += `C${c1x.toFixed(1)},${c1y.toFixed(1)} ${c2x.toFixed(1)},${c2y.toFixed(1)} ${points[i + 1].x.toFixed(1)},${points[i + 1].y.toFixed(1)}`
  }
  return d
}

export function smoothAreaPath(points: ChartPoint[], baselineY: number): string {
  if (points.length < 2) return ''
  const line = smoothLinePath(points)
  const first = points[0]
  const last = points[points.length - 1]
  return `${line}L${last.x.toFixed(1)},${baselineY.toFixed(1)}L${first.x.toFixed(1)},${baselineY.toFixed(1)}Z`
}

export function sparklinePaths(
  values: number[],
  width: number,
  height: number,
  capacity = 24,
  padY = 1.5,
): { line: string; area: string; lastX: number; lastY: number } {
  if (!values.length) {
    return { line: '', area: '', lastX: width, lastY: height - padY }
  }
  const slice = values.slice(-capacity)
  const count = slice.length
  const slots = Math.max(capacity - 1, 1)
  const usableHeight = Math.max(1, height - padY * 2)
  const startSlot = Math.max(0, capacity - count)
  const points: ChartPoint[] = slice.map((raw, i) => {
    const pct = clampPercent(raw)
    const x = count === 1 ? width : ((startSlot + i) / slots) * width
    const y = padY + (1 - pct / 100) * usableHeight
    return { x, y }
  })
  const last = points[points.length - 1]
  if (points.length === 1) {
    const flat: ChartPoint[] = [
      { x: 0, y: last.y },
      { x: width, y: last.y },
    ]
    return {
      line: smoothLinePath(flat),
      area: smoothAreaPath(flat, height),
      lastX: last.x,
      lastY: last.y,
    }
  }
  return {
    line: smoothLinePath(points),
    area: smoothAreaPath(points, height),
    lastX: last.x,
    lastY: last.y,
  }
}
