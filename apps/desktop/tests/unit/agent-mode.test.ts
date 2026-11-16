import { describe, expect, it } from 'vitest'
import { initialMode, submitsPrompt } from '../../src/workbench/mode'

describe('workbench mode migration', () => {
  it('defaults new users to Agentic while retaining an existing Classic layout', () => {
    expect(initialMode(null, null)).toBe('agentic')
    expect(initialMode(null, { version: 2, dock: {} })).toBe('classic')
    expect(initialMode('agentic', { version: 2, dock: {} })).toBe('agentic')
    expect(initialMode('classic', null)).toBe('classic')
    expect(initialMode('invalid', null)).toBe('agentic')
  })
  it('maps the persisted pre-rename Agent mode to Agentic', () => {
    expect(initialMode('agent', { version: 2, dock: {} })).toBe('agentic')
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
