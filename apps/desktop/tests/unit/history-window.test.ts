import { expect, it } from 'vitest'
import { HistoryHeights } from '../../src/agentic/historyWindow'

it('maps measured offsets to a bounded viewport even for a million rows', () => {
  const heights = new HistoryHeights(100)
  heights.reset(Array.from({ length: 1_000_000 }, (_, index) => String(index)))
  heights.measure('500000', 3000)
  expect(heights.at(50_002_000)).toBe(500000)
  expect(heights.offset(500001)).toBe(50_003_000)
  const range = heights.window(50_002_000, 800)
  expect(range.start).toBe(499998)
  expect(range.end - range.start).toBeLessThanOrEqual(12)
})
it('retains dynamic heights across prepends and branch replacement', () => {
  const heights = new HistoryHeights(100)
  heights.reset(['b', 'c'])
  heights.measure('b', 375)
  heights.reset(['a', 'b', 'c'])
  expect(heights.offset(2)).toBe(475)
  expect(heights.at(474)).toBe(1)
  heights.reset(['a', 'd'])
  expect(heights.index('b')).toBe(-1)
  expect(heights.total).toBe(200)
  expect(heights.measure('d', Number.NaN)).toBe(false)
})
it('fills the viewport with short rows before adding bounded overscan', () => {
  const heights = new HistoryHeights(30)
  heights.reset(Array.from({ length: 100 }, (_, index) => String(index)))
  for (const top of [0, 900]) {
    const range = heights.window(top, 800)
    expect(heights.offset(range.start)).toBeLessThanOrEqual(top)
    expect(heights.offset(range.end)).toBeGreaterThanOrEqual(top + 800)
    expect(range.end - range.start).toBeLessThanOrEqual(Math.ceil(800 / 30) + 5)
  }
})
