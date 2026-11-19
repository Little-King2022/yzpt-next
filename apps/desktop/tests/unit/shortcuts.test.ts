import { describe, expect, it } from 'vitest'
import { formatShortcut, shortcutKey } from '../../src/app/shortcuts'

describe('desktop shortcuts', () => {
  it.each([
    ['n', { metaKey: true }, true, 'Ctrl+N'],
    ['n', { ctrlKey: true }, false, 'Ctrl+N'],
    ['n', { ctrlKey: true }, true, undefined],
    ['n', { metaKey: true }, false, undefined],
    ['n', { metaKey: true, shiftKey: true }, true, 'Ctrl+Shift+N'],
    ['n', { ctrlKey: true, altKey: true }, false, undefined],
    ['n', { metaKey: true, isComposing: true }, true, undefined],
    ['n', { metaKey: true, defaultPrevented: true }, true, undefined],
    ['Backspace', { metaKey: true }, true, 'Delete'],
    ['Backspace', { metaKey: true, repeat: true }, true, undefined],
    ['Backspace', {}, true, 'Backspace'],
    ['Backspace', { ctrlKey: true }, false, 'Ctrl+Backspace'],
    ['Delete', {}, true, 'Delete'],
    ['Delete', {}, false, 'Delete'],
    ['Z', { metaKey: true, shiftKey: true }, true, 'Ctrl+Y'],
    ['y', { ctrlKey: true }, false, 'Ctrl+Y'],
  ] as const)('normalizes %s with %j (Mac=%s)', (key, modifiers, mac, expected) => {
    expect(shortcutKey({ key, ...modifiers } as KeyboardEvent, mac)).toBe(expected)
  })

  it.each([
    ['Ctrl+N', 'CMD+N'],
    ['Ctrl+Shift+N', 'CMD+Shift+N'],
    ['Ctrl+Y', 'CMD+Shift+Z'],
    ['Delete', 'CMD+⌫'],
    ['F2', 'F2'],
  ])('formats %s by platform', (shortcut, macLabel) => {
    expect(formatShortcut(shortcut, true)).toBe(macLabel)
    expect(formatShortcut(shortcut, false)).toBe(shortcut)
  })
})
