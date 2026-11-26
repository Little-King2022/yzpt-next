import { expect, it, vi } from 'vitest'
import { checkDinoCacheFirst } from '../../src/modelops/dinov3'

const cacheMiss = () => Object.assign(new Error('Cache miss'), { code: 'hub_download_required' })

it('submits with the cached base without opening a confirmation', async () => {
  const submit = vi.fn().mockResolvedValue('job')
  const confirm = vi.fn()
  expect(await checkDinoCacheFirst(submit, confirm)).toBe('job')
  expect(submit.mock.calls).toEqual([[true]])
  expect(confirm).not.toHaveBeenCalled()
})

it('requires confirmation to submit a download after a cache miss', async () => {
  const submit = vi.fn().mockRejectedValueOnce(cacheMiss()).mockResolvedValueOnce('job')
  const confirm = vi.fn().mockResolvedValue(undefined)
  expect(await checkDinoCacheFirst(submit, confirm)).toBe('job')
  expect(submit.mock.calls).toEqual([[true], [false]])
  expect(confirm).toHaveBeenCalledOnce()
  expect(confirm.mock.invocationCallOrder[0]).toBeLessThan(submit.mock.invocationCallOrder[1]!)
})

it('leaves a cancelled download unsubmitted and surfaces unrelated errors', async () => {
  const submit = vi
    .fn()
    .mockRejectedValueOnce(cacheMiss())
    .mockRejectedValueOnce(new Error('offline'))
  const confirm = vi.fn().mockRejectedValue('cancel')
  expect(await checkDinoCacheFirst(submit, confirm)).toBeUndefined()
  expect(submit.mock.calls).toEqual([[true]])
  await expect(checkDinoCacheFirst(submit, confirm)).rejects.toThrow('offline')
  expect(confirm).toHaveBeenCalledOnce()
})
