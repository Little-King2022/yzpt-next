// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from 'vitest'
import { when } from '../../src/app/commands'
import { groupLevels, ribbon } from '../../src/ribbon/manifest'
import { History } from '../../src/app/history'
import { createPinia, setActivePinia } from 'pinia'
import { useCommands } from '../../src/app/commands'
import { useWorkbench } from '../../src/stores/workbench'

describe('command conditions', () => {
  it('honors wip, stub and hidden flags', async () => {
    setActivePinia(createPinia())
    const store = useWorkbench(),
      registry = useCommands()
    store.connected = true
    const command = registry.byId['project.new']
    command.flag = 'wip'
    await registry.execute(command.id)
    expect(store.dialog).toBeNull()
    command.flag = 'stub'
    await registry.execute(command.id)
    expect(store.dialog).toBe('project')
    command.flag = 'hidden'
    expect(registry.enabled(command)).toBe(false)
  })
  it.each([
    ['workspace.open && doc.type == "map"', true],
    ['workspace.open && !job.running', true],
    ['missing || workspace.open', true],
    ['missing && workspace.open', false],
    ['(workspace.open && missing) || !job.running', true],
    ['doc.type != "table"', true],
    ['process.exit()', false],
    ['true || (', false],
    ['workspace.open; alert(1)', false],
  ])('%s', (expression, expected) => {
    expect(
      when(expression, { 'workspace.open': true, 'doc.type': 'map', 'job.running': false }),
    ).toBe(expected)
  })
})
describe('ribbon adaptation', () => {
  it('collapses by priority within small widths', () => {
    const groups = ribbon[0].groups
    expect(groupLevels(groups, 400).some((level) => level === 3)).toBe(true)
    expect(groupLevels(groups, 400)[0]).toBeGreaterThanOrEqual(groupLevels(groups, 400)[1])
    expect(groupLevels(groups, 3000).every((level) => level === 0)).toBe(true)
  })
})
describe('edit history', () => {
  it('keeps snapshots detached from mutable consumers', () => {
    const initial = { name: 'first' },
      stack = new History(initial)
    initial.name = 'mutated'
    const edited = stack.push({ name: 'second' })
    edited.name = 'consumer mutation'
    expect(stack.undo().name).toBe('first')
    expect(stack.redo().name).toBe('second')
  })
  it('invalidates redo after a new branch', () => {
    const stack = new History(0)
    stack.push(1)
    stack.push(2)
    expect(stack.undo()).toBe(1)
    expect(stack.redo()).toBe(2)
    stack.undo()
    stack.push(3)
    expect(stack.canRedo).toBe(false)
    expect(stack.undo()).toBe(1)
  })
})
