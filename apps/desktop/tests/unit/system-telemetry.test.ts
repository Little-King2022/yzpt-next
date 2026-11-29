import { describe, expect, it } from 'vitest'
import {
  clickMonitorPill,
  createMonitorPopoverState,
  dismissMonitorPopover,
  formatBytes,
  formatBytesCompact,
  formatFreq,
  formatRate,
  formatUptime,
  hoverMonitorPill,
  isMonitorPopoverOpen,
  leaveMonitorPill,
  loadLevel,
  selectMonitorTab,
  seriesStats,
  smoothAreaPath,
  smoothLinePath,
  sparklinePaths,
  tempLevel,
  toggleMonitorPin,
} from '../../src/shell/telemetry'

describe('system telemetry formatting', () => {
  it('formats bytes and compact sizes cleanly', () => {
    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(512 * 1024 * 1024)).toBe('512 MB')
    expect(formatBytes(7.25 * 1024 ** 3)).toBe('7.3 GB')
    expect(formatBytesCompact(7.25 * 1024 ** 3)).toBe('7.3G')
    expect(formatBytesCompact(512 * 1024 ** 2)).toBe('512M')
  })

  it('formats throughput, frequency, and uptime', () => {
    expect(formatRate(0)).toBe('0 B/s')
    expect(formatRate(12.5 * 1024 * 1024)).toBe('12.5 MB/s')
    expect(formatFreq(2904)).toBe('2.90 GHz')
    expect(formatFreq(850)).toBe('850 MHz')
    expect(formatFreq(null)).toBe('—')
    expect(formatUptime(40)).toBe('< 1分')
    expect(formatUptime(3 * 3600 + 15 * 60)).toBe('3时 15分')
    expect(formatUptime(2 * 86400 + 5 * 3600)).toBe('2天 5时')
  })

  it('classifies load and thermal thresholds and computes stats', () => {
    expect(loadLevel(25)).toBe('normal')
    expect(loadLevel(70)).toBe('warn')
    expect(loadLevel(90)).toBe('high')
    expect(tempLevel(55)).toBe('normal')
    expect(tempLevel(75)).toBe('warn')
    expect(tempLevel(85)).toBe('high')
    expect(seriesStats([10, 50, 30])).toEqual({ latest: 30, avg: 30, peak: 50 })
    expect(seriesStats([])).toEqual({ latest: 0, avg: 0, peak: 0 })
  })
})

describe('monotone cubic spline paths', () => {
  it('generates smooth cubic paths that never overshoot bounds on step changes', () => {
    const points = [
      { x: 0, y: 100 },
      { x: 10, y: 100 },
      { x: 20, y: 0 },
      { x: 30, y: 0 },
      { x: 40, y: 100 },
    ]
    const line = smoothLinePath(points)
    expect(line.startsWith('M0.0,100.0C')).toBe(true)
    const yValues = [...line.matchAll(/,(-?\d+(?:\.\d+)?)/g)].map((m) => Number(m[1]))
    expect(Math.min(...yValues)).toBeGreaterThanOrEqual(0)
    expect(Math.max(...yValues)).toBeLessThanOrEqual(100)

    const area = smoothAreaPath(points, 100)
    expect(area.endsWith('L40.0,100.0L0.0,100.0Z')).toBe(true)
  })

  it('builds right-aligned sparkline paths for empty, single, and multi-sample buffers', () => {
    expect(sparklinePaths([], 30, 12).line).toBe('')
    const single = sparklinePaths([50], 30, 12, 24)
    expect(single.line).toContain('M0.0,')
    expect(single.area).toContain('Z')
    const multi = sparklinePaths([10, 40, 80, 60], 30, 12, 24)
    expect(multi.line.startsWith('M')).toBe(true)
    expect(multi.lastX).toBeCloseTo(30, 1)
  })
})

describe('status bar monitor hover and click transitions', () => {
  it('switches active panel on hover without clicking across cpu, memory, and gpu', () => {
    let state = createMonitorPopoverState()
    state = hoverMonitorPill(state, 'cpu', false)
    expect(state.activeTab).toBe('cpu')
    expect(state.hoveredPill).toBe('cpu')

    state = hoverMonitorPill(state, 'memory', false)
    expect(state.activeTab).toBe('memory')
    expect(state.hoveredPill).toBe('memory')

    state = hoverMonitorPill(state, 'gpu', false)
    expect(state.activeTab).toBe('gpu')
    expect(state.hoveredPill).toBe('gpu')

    state = leaveMonitorPill(state, 'gpu')
    expect(state.hoveredPill).toBeNull()
    expect(state.activeTab).toBe('gpu')
  })

  it('continues following hover after a metric pill has been clicked or dismissed', () => {
    let state = createMonitorPopoverState()
    state = clickMonitorPill(state, 'cpu', false)
    expect(isMonitorPopoverOpen(state, false)).toBe(true)
    expect(state.activeTab).toBe('cpu')

    // Moving to another pill without clicking switches immediately to that metric panel.
    state = hoverMonitorPill(state, 'memory', false)
    expect(state.activeTab).toBe('memory')
    expect(isMonitorPopoverOpen(state, false)).toBe(true)

    // Clicking the newly hovered pill keeps the popover open instead of toggling closed.
    state = clickMonitorPill(state, 'memory', false)
    expect(isMonitorPopoverOpen(state, false)).toBe(true)
    expect(state.activeTab).toBe('memory')

    // Clicking the same pill a second time closes the unpinned popover.
    state = clickMonitorPill(state, 'memory', false)
    expect(isMonitorPopoverOpen(state, false)).toBe(false)

    // Hovering a different pill afterwards switches cleanly to that pill's panel.
    state = hoverMonitorPill(state, 'gpu', false)
    expect(state.activeTab).toBe('gpu')
  })

  it('preserves pinned popover on outside dismiss and still switches tabs on hover or dashboard select', () => {
    let state = createMonitorPopoverState()
    state = hoverMonitorPill(state, 'cpu', false)
    state = toggleMonitorPin(state)
    expect(state.pinned).toBe(true)
    expect(isMonitorPopoverOpen(state, false)).toBe(true)

    state = dismissMonitorPopover(state)
    expect(isMonitorPopoverOpen(state, false)).toBe(true)

    state = selectMonitorTab(state, 'overview')
    expect(state.activeTab).toBe('overview')

    state = hoverMonitorPill(state, 'gpu', false)
    expect(state.activeTab).toBe('gpu')

    // Detached window mode does not hijack activeTab on status bar hover.
    state = hoverMonitorPill(state, 'cpu', true)
    expect(state.activeTab).toBe('gpu')
    state = clickMonitorPill(state, 'cpu', true)
    expect(state.activeTab).toBe('cpu')

    state = dismissMonitorPopover(state, true)
    expect(state.pinned).toBe(false)
    expect(isMonitorPopoverOpen(state, false)).toBe(false)
  })
})
