import { describe, expect, it } from 'vitest'
import { filterLog, parseLog } from '../../src/developer/logLines'
import { eventSummary, STREAM_TYPES } from '../../src/developer/agentEvents'

describe('developer log parsing', () => {
  const lines = parseLog([
    '2026-11-18 10:00:00.000 | INFO     | app.api:run:1 - 启动\n',
    '2026-11-18 10:00:01.000 | WARNING  | app.jobs:x:2 - 缓存不足\n',
    '2026-11-18 10:00:02.000 | ERROR    | app.agent:y:3 - 失败\n',
    'Traceback (most recent call last):\n',
    '[2026-11-18 10:00:03.000] [warn] backend restarted\n',
    '[2026-11-18 10:00:04.000] [debug] ipc\n',
  ])

  it('reads loguru and electron-log levels and carries them to continuation lines', () => {
    expect(lines.map((line) => line.level)).toEqual([
      'info',
      'warning',
      'error',
      'error',
      'warning',
      'debug',
    ])
    expect(lines[0].text).toBe('2026-11-18 10:00:00.000 | INFO     | app.api:run:1 - 启动')
  })

  it('filters by minimum level and text', () => {
    expect(filterLog(lines, 'warning', '').map((line) => line.index)).toEqual([1, 2, 3, 4])
    expect(filterLog(lines, 'debug', 'TRACEBACK').map((line) => line.index)).toEqual([3])
  })
})

describe('agent event summary', () => {
  it('prefers known fields and truncates raw payloads', () => {
    expect(
      eventSummary({
        type: 'tool.failed',
        payload: { toolName: 'read_raster', errorText: '路径无效' },
      }),
    ).toBe('read_raster · 路径无效')
    expect(eventSummary({ type: 'x', payload: { blob: 'a'.repeat(400) } })).toHaveLength(241)
    expect(STREAM_TYPES.has('text.delta')).toBe(true)
  })
})

describe('token formatting', () => {
  it('uses K/M/B with at most two decimals', async () => {
    const { formatTokens } = await import('../../src/developer/tokens')
    expect(formatTokens(950)).toBe('950')
    expect(formatTokens(1234)).toBe('1.23K')
    expect(formatTokens(12230)).toBe('12.23K')
    expect(formatTokens(1500)).toBe('1.5K')
    expect(formatTokens(2000)).toBe('2K')
    expect(formatTokens(999_995)).toBe('1M')
    expect(formatTokens(3_456_789)).toBe('3.46M')
    expect(formatTokens(1_200_000_000)).toBe('1.2B')
    expect(formatTokens(0)).toBe('0')
  })
})
