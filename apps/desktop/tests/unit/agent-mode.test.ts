import { describe, expect, it } from 'vitest'
import { initialMode, submitsPrompt } from '../../src/workbench/mode'

describe('workbench mode migration', () => {
  it('defaults new users to Agent while retaining an existing Classic layout', () => {
    expect(initialMode(null, null)).toBe('agent')
    expect(initialMode(null, { version: 2, dock: {} })).toBe('classic')
    expect(initialMode('agent', { version: 2, dock: {} })).toBe('agent')
    expect(initialMode('classic', null)).toBe('classic')
    expect(initialMode('invalid', null)).toBe('agent')
  })
})
describe('Chinese prompt input', () => {
  const enter = { key: 'Enter', shiftKey: false, isComposing: false, keyCode: 13 }
  it('submits Enter but preserves composition confirmation and multiline input', () => {
    expect(submitsPrompt(enter)).toBe(true)
    expect(submitsPrompt({ ...enter, isComposing: true })).toBe(false)
    expect(submitsPrompt({ ...enter, keyCode: 229 })).toBe(false)
    expect(submitsPrompt({ ...enter, shiftKey: true })).toBe(false)
    expect(submitsPrompt({ ...enter, key: 'a' })).toBe(false)
  })
})
