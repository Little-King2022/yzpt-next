import { showContextMenu, type MenuEntry } from './contextMenu'
import { t } from './i18n'

type Field = HTMLInputElement | HTMLTextAreaElement
const textTypes = new Set(['text', 'search', 'url', 'email', 'tel', 'password', 'number', ''])

function editableField(target: EventTarget | null): Field | null {
  if (target instanceof HTMLTextAreaElement) return target
  if (target instanceof HTMLInputElement && textTypes.has(target.type)) return target
  return null
}

async function paste(field: Field) {
  field.focus()
  if (document.execCommand('paste')) return
  const text = await navigator.clipboard.readText()
  if (!document.execCommand('insertText', false, text))
    field.setRangeText(text, field.selectionStart ?? 0, field.selectionEnd ?? 0, 'end')
}

/**
 * Native-style edit menu for text fields and selected text. Electron has no default context
 * menu, so right-clicking an input or a selection otherwise does nothing. Menus that handle
 * their own right-click call preventDefault first and are left alone.
 */
export function editContextMenu(event: MouseEvent) {
  if (event.defaultPrevented) return
  const field = editableField(event.target)
  const selection = window.getSelection()?.toString() ?? ''
  if (!field && !selection) return
  const hasSelection = field
    ? (field.selectionStart ?? 0) !== (field.selectionEnd ?? 0)
    : !!selection
  const readOnly = !field || field.readOnly || field.disabled
  const items: (MenuEntry | false)[] = [
    !!field && {
      label: t('cut'),
      icon: 'cut',
      shortcut: 'Ctrl+X',
      disabled: readOnly || !hasSelection || field.type === 'password',
      run: () => {
        field.focus()
        document.execCommand('cut')
      },
    },
    {
      label: t('copy'),
      icon: 'copy',
      shortcut: 'Ctrl+C',
      disabled: !hasSelection || field?.type === 'password',
      run: () => {
        if (field) {
          field.focus()
          document.execCommand('copy')
        } else void navigator.clipboard.writeText(selection)
      },
    },
    !!field && {
      label: t('paste'),
      icon: 'clipboard_paste',
      shortcut: 'Ctrl+V',
      disabled: readOnly,
      run: () => paste(field),
    },
    !!field && {
      label: t('selectAll'),
      shortcut: 'Ctrl+A',
      divided: true,
      run: () => {
        field.focus()
        field.select()
      },
    },
  ]
  showContextMenu(event, items)
}
