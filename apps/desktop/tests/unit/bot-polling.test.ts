import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.hoisted(() => vi.fn())
vi.mock('../../src/api/client', () => ({
  api: () => ({ GET: get }),
  unwrap: (value: { data: unknown }) => value.data,
}))
import { useBot } from '../../src/stores/bot'

describe('shared delegation refresh', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.useFakeTimers()
    get.mockReset()
  })
  afterEach(() => {
    useBot().$dispose()
    vi.useRealTimers()
  })

  it('shares in-flight reads, while explicit post-mutation refreshes bypass older reads', async () => {
    const pending: ((value: { data: unknown[] }) => void)[] = []
    get.mockImplementation(() => new Promise(resolve => pending.push(resolve)))
    const bot = useBot()
    const first = bot.loadDelegations()
    const second = bot.loadDelegations()
    expect(get).toHaveBeenCalledOnce()
    const fresh = bot.loadDelegations(30, true)
    expect(get).toHaveBeenCalledTimes(2)
    pending[0]({ data: [] })
    await Promise.all([first, second])
    const joined = bot.loadDelegations()
    expect(get).toHaveBeenCalledTimes(2)
    pending[1]({ data: [] })
    await Promise.all([fresh, joined])
  })

  it('uses one poll for many cards and releases it with the final subscriber', async () => {
    get.mockResolvedValue({ data: [] })
    const bot = useBot()
    const releases = Array.from({ length: 40 }, () => bot.watchDelegations())
    await vi.advanceTimersByTimeAsync(2000)
    expect(get).toHaveBeenCalledOnce()
    for (const release of releases.slice(0, -1)) release()
    await vi.advanceTimersByTimeAsync(2000)
    expect(get).toHaveBeenCalledTimes(2)
    releases.at(-1)!()
    await vi.advanceTimersByTimeAsync(4000)
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('does not let a slower older read overwrite refreshed delegation state', async () => {
    const pending: ((value: { data: unknown[] }) => void)[] = []
    get.mockImplementation(() => new Promise(resolve => pending.push(resolve)))
    const bot = useBot()
    const older = bot.loadDelegations()
    const fresh = bot.loadDelegations(30, true)
    pending[1]({ data: [{ id: 'fresh', status: 'cancelled' }] })
    await fresh
    pending[0]({ data: [{ id: 'older', status: 'running' }] })
    await older
    expect(bot.delegations[0].id).toBe('fresh')
  })
})
