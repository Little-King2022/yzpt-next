import { nextTick } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { afterStartupLayout } from '../../src/shell/launch'

let frames: Map<number, FrameRequestCallback>
let layout: ReturnType<typeof vi.fn>
beforeEach(() => {
  vi.useFakeTimers()
  frames = new Map()
  let id = 0
  layout = vi.fn()
  vi.stubGlobal('document', { documentElement: { getBoundingClientRect: layout } })
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    frames.set(++id, callback)
    return id
  })
  vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id))
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
function frame() {
  const [id, callback] = [...frames][0]
  frames.delete(id)
  callback(0)
}

it('uses two real frames when they arrive before the startup deadline', async () => {
  let done = false
  const pending = afterStartupLayout(new AbortController().signal).then(() => { done = true })
  await nextTick()
  frame()
  await Promise.resolve()
  expect(done).toBe(false)
  frame()
  await pending
  expect(layout).not.toHaveBeenCalled()
  expect(frames.size).toBe(0)
  expect(vi.getTimerCount()).toBe(0)
})

it('reads flushed layout after 100ms when a hidden window does not deliver frames', async () => {
  const pending = afterStartupLayout(new AbortController().signal)
  await nextTick()
  await vi.advanceTimersByTimeAsync(99)
  expect(layout).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  await pending
  expect(layout).toHaveBeenCalledOnce()
  expect(frames.size).toBe(0)
  expect(vi.getTimerCount()).toBe(0)
})

it('cancels an outstanding second frame without measuring or leaving callbacks', async () => {
  const controller = new AbortController()
  const pending = afterStartupLayout(controller.signal)
  await nextTick()
  frame()
  controller.abort()
  await pending
  expect(layout).not.toHaveBeenCalled()
  expect(frames.size).toBe(0)
  expect(vi.getTimerCount()).toBe(0)
})

it('does not schedule startup work after cancellation before Vue has flushed', async () => {
  const controller = new AbortController()
  const pending = afterStartupLayout(controller.signal)
  controller.abort()
  await pending
  expect(layout).not.toHaveBeenCalled()
  expect(frames.size).toBe(0)
  expect(vi.getTimerCount()).toBe(0)
})
