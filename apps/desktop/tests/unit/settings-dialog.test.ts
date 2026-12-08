import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useSettingsDialog } from '../../src/stores/settings'
import { confirmState, settleConfirm } from '../../src/app/confirm'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => {
  if (confirmState.open) settleConfirm(false)
})

describe('settings draft protection', () => {
  it('closes a clean dialog without confirmation', async () => {
    const dialog = useSettingsDialog()
    dialog.show('model')
    expect(await dialog.close()).toBe(true)
    expect(dialog.open).toBe(false)
    expect(confirmState.open).toBe(false)
  })

  it('keeps all page drafts when continuing to edit and can confirm a later close', async () => {
    const dialog = useSettingsDialog()
    dialog.show('model')
    dialog.markDirty('model', true)
    dialog.markDirty('memory', true)
    dialog.show('appearance')
    const firstClose = dialog.close()
    expect(confirmState.open).toBe(true)
    expect(await dialog.close()).toBe(false)
    settleConfirm(false)
    expect(await firstClose).toBe(false)
    expect(dialog.open).toBe(true)
    expect(dialog.dirtyPages).toEqual(['model', 'memory'])
    expect(dialog.tab).toBe('appearance')

    const secondClose = dialog.close()
    settleConfirm(true)
    expect(await secondClose).toBe(true)
    expect(dialog.open).toBe(false)
    expect(dialog.dirtyPages).toEqual([])
  })

  it('blocks close while any page is saving and allows it after successful saves', async () => {
    const dialog = useSettingsDialog()
    dialog.show('model')
    dialog.markDirty('model', true)
    dialog.markSaving('model', true)
    dialog.markSaving('memory', true)
    dialog.show('appearance')
    expect(await dialog.close()).toBe(false)
    expect(confirmState.open).toBe(false)
    dialog.open = false
    expect(dialog.open).toBe(true)
    dialog.markSaving('model', false)
    dialog.markDirty('model', false)
    expect(await dialog.close()).toBe(false)
    dialog.markSaving('memory', false)
    expect(await dialog.close()).toBe(true)
  })

  it('preserves a failed save as a draft that still requires an explicit discard', async () => {
    const dialog = useSettingsDialog()
    dialog.show('bot')
    dialog.markDirty('bot', true)
    dialog.markSaving('bot', true)
    expect(await dialog.close()).toBe(false)
    dialog.markSaving('bot', false)
    const closing = dialog.close()
    expect(confirmState.open).toBe(true)
    settleConfirm(false)
    expect(await closing).toBe(false)
    expect(dialog.dirtyPages).toEqual(['bot'])
    expect(dialog.open).toBe(true)
  })

  it('does not discard a request that starts while confirmation is pending', async () => {
    const dialog = useSettingsDialog()
    dialog.show('memory')
    dialog.markDirty('memory', true)
    const closing = dialog.close()
    dialog.markSaving('memory', true)
    settleConfirm(true)
    expect(await closing).toBe(false)
    expect(dialog.open).toBe(true)
    expect(dialog.dirtyPages).toEqual(['memory'])
  })
})
