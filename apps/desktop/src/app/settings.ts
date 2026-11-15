import type { components } from '../api/schema'

export type CacheMode = 'auto' | 'manual'
export type SystemResources = components['schemas']['SystemResources']

export function validCacheValue(value: unknown, totalMb: number): value is number {
  return (
    typeof value === 'number' &&
    Number.isInteger(value) &&
    value >= 128 &&
    value <= Math.floor(totalMb / 2)
  )
}

export function cacheDisplay(mode: CacheMode, resources: SystemResources, manual?: number) {
  return {
    editable: mode === 'manual' && !resources.env_override,
    disabled: resources.env_override,
    environmentTag: resources.env_override,
    value: resources.env_override
      ? resources.effective_cache_mb
      : mode === 'auto'
        ? resources.auto_cache_mb
        : (manual ?? resources.effective_cache_mb),
    min: 128,
    max: Math.floor(resources.total_mb / 2),
  }
}
