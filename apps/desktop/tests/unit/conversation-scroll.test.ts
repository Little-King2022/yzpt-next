import { describe, expect, it } from 'vitest'
import { followsAfterScroll } from '../../src/agentic/conversationScroll'

describe('conversation scroll following', () => {
  it('keeps following when history above the viewport grows before the next animation frame', () => {
    expect(followsAfterScroll(true, 1200, 1200, 600)).toBe(true)
    expect(followsAfterScroll(true, 1200, 1800, 400)).toBe(true)
  })
  it('respects an upward reader scroll and resumes only upon reaching the bottom', () => {
    expect(followsAfterScroll(true, 1800, 1400, 400)).toBe(false)
    expect(followsAfterScroll(false, 1400, 1600, 200)).toBe(false)
    expect(followsAfterScroll(false, 1600, 1780, 20)).toBe(true)
  })
})
