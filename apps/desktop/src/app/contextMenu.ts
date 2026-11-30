import { reactive } from 'vue'
import { useCommands } from './commands'
import { t } from './i18n'

export interface MenuEntry {
  label: string
  icon?: string
  shortcut?: string
  disabled?: boolean
  danger?: boolean
  /** Radio-style state for choice menus such as sort order. */
  checked?: boolean
  /** Draw a separator above this entry. */
  divided?: boolean
  run: () => unknown
}
type Maybe = MenuEntry | false | null | undefined
type MenuLayout = 'list' | 'toolbar'

export const contextMenu = reactive({
  open: false,
  x: 0,
  y: 0,
  title: '',
  layout: 'list' as MenuLayout,
  anchor: null as { center: number; top: number; bottom: number } | null,
  items: [] as MenuEntry[],
})

/**
 * Open the shared context menu. Right clicks open at the pointer; clicks on a "more" button
 * open under the button.
 */
export function showContextMenu(event: MouseEvent, items: Maybe[], title = '', layout: MenuLayout = 'list') {
  event.preventDefault()
  event.stopPropagation()
  const list = items.filter(Boolean) as MenuEntry[]
  if (!list.length) return
  let { clientX: x, clientY: y } = event
  if (event.type !== 'contextmenu' && event.currentTarget instanceof HTMLElement) {
    const rect = event.currentTarget.getBoundingClientRect()
    x = rect.left
    y = rect.bottom + 2
  }
  const bounds = layout === 'toolbar' && event.currentTarget instanceof HTMLElement
    ? event.currentTarget.getBoundingClientRect() : null
  const anchor = bounds ? { center: bounds.left + bounds.width / 2, top: bounds.top, bottom: bounds.bottom } : null
  Object.assign(contextMenu, { open: true, x, y, title, items: list, layout, anchor })
}

export function closeContextMenu() {
  contextMenu.open = false
}

/** Menu entry backed by a registered command, sharing its label, icon, shortcut and state. */
export function commandEntry(id: string, extra: Partial<MenuEntry> = {}): MenuEntry {
  const commands = useCommands(),
    command = commands.byId[id]
  return {
    label: t(command.title),
    icon: command.icon,
    shortcut: command.shortcut,
    disabled: !commands.enabled(command) || command.flag === 'wip',
    run: () => commands.execute(id),
    ...extra,
  }
}
