import { describe, expect, it } from 'vitest'
import { cacheDisplay, validCacheValue, type SystemResources } from '../../src/app/settings'

const resources: SystemResources = {
  total_mb: 16384,
  available_mb: 6144,
  cpu_slots: 2,
  auto_cache_mb: 448,
  effective_cache_mb: 512,
  mode: 'manual',
  env_override: false,
}
describe('processing cache settings', () => {
  it.each([128, 512, 8192])('accepts bounded integer %s', (value) => {
    expect(validCacheValue(value, resources.total_mb)).toBe(true)
  })
  it.each([127, 8193, 512.5, NaN, Infinity, undefined, '512', true])('rejects %s', (value) => {
    expect(validCacheValue(value, resources.total_mb)).toBe(false)
  })
  it('shows computed auto cache as read-only', () => {
    expect(cacheDisplay('auto', resources, 1024)).toEqual({
      editable: false,
      disabled: false,
      environmentTag: false,
      value: 448,
      min: 128,
      max: 8192,
    })
  })
  it('shows saved manual cache with bounds from hardware', () => {
    expect(cacheDisplay('manual', resources, 512)).toEqual({
      editable: true,
      disabled: false,
      environmentTag: false,
      value: 512,
      min: 128,
      max: 8192,
    })
  })
  it.each(['auto', 'manual'] as const)(
    'locks %s for an environment override and shows its effective value',
    (mode) => {
      const view = cacheDisplay(
        mode,
        { ...resources, effective_cache_mb: 4096, env_override: true },
        512,
      )
      expect(view.disabled).toBe(true)
      expect(view.editable).toBe(false)
      expect(view.environmentTag).toBe(true)
      expect(view.value).toBe(4096)
    },
  )
})
