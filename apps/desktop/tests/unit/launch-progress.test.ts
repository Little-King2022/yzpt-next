import { expect, test } from 'vitest'
import { estimateLaunchProgress } from '../../src/shell/launch'

test('startup progress slows as it advances and leaves room for completion', () => {
  expect(estimateLaunchProgress(0)).toBe(0)
  expect(estimateLaunchProgress(250)).toBeGreaterThan(0)

  const firstSecond = estimateLaunchProgress(1_000)
  const secondSecond = estimateLaunchProgress(2_000)
  expect(secondSecond).toBeGreaterThan(firstSecond)
  expect(secondSecond - firstSecond).toBeLessThan(firstSecond)

  const longWait = estimateLaunchProgress(30_000)
  expect(longWait).toBeGreaterThan(secondSecond)
  expect(estimateLaunchProgress(60_000)).toBeGreaterThan(longWait)
  expect(estimateLaunchProgress(3_600_000)).toBeLessThanOrEqual(95)
})
