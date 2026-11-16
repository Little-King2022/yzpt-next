import { describe, expect, it, vi } from 'vitest'
import RenderEvent from 'ol/render/Event'
import type { FrameState } from 'ol/Map'
import { clipSwipe } from '../../src/map/navigation'

describe('swipe clipping in viewport coordinates', () => {
  const fixture = (transform = [1, 0, 0, 1, 0, 0]) => {
    const context = {
      save: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      closePath: vi.fn(),
      clip: vi.fn(),
    }
    const event = new RenderEvent(
      'prerender',
      transform,
      { size: [200, 100] } as FrameState,
      context as unknown as CanvasRenderingContext2D,
    )
    return { context, event }
  }
  it('keeps a vertical divider fixed on screen when the map canvas is rotated and scaled', () => {
    const { context, event } = fixture([0, 2, -2, 0, 200, 0])
    expect(clipSwipe(event, 'vertical', 0.25)).toBe(true)
    expect(context.moveTo).toHaveBeenCalledWith(200, 0)
    expect(context.lineTo.mock.calls).toEqual([
      [200, 100],
      [0, 100],
      [0, 0],
    ])
    expect(context.save).toHaveBeenCalledOnce()
    expect(context.clip).toHaveBeenCalledOnce()
  })
  it('clips the upper half for horizontal comparison', () => {
    const { context, event } = fixture([2, 0, 0, 2, 10, 20])
    expect(clipSwipe(event, 'horizontal', 0.5)).toBe(true)
    expect(context.moveTo).toHaveBeenCalledWith(10, 20)
    expect(context.lineTo.mock.calls).toEqual([
      [410, 20],
      [410, 120],
      [10, 120],
    ])
  })
  it('supports fully revealing either image at the divider endpoints', () => {
    const { context, event } = fixture()
    clipSwipe(event, 'vertical', 0)
    expect(context.lineTo.mock.calls).toEqual([
      [0, 0],
      [0, 100],
      [0, 100],
    ])
    context.lineTo.mockClear()
    clipSwipe(event, 'vertical', 1)
    expect(context.lineTo.mock.calls).toEqual([
      [200, 0],
      [200, 100],
      [0, 100],
    ])
  })
  it('does not save canvas state for events without a render context', () => {
    expect(clipSwipe(new RenderEvent('prerender'), 'vertical', 0.5)).toBe(false)
  })
})
