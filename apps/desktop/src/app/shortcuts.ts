export const isMac = typeof window !== 'undefined' && window.yzpt?.app.platform === 'darwin'

/** Shortcut definitions use Windows notation. Normalize the event to the same notation. */
export function shortcutKey(event: KeyboardEvent, mac = isMac): string | undefined {
  if (event.defaultPrevented || event.isComposing || event.repeat || event.altKey) return
  if (mac ? event.ctrlKey : event.metaKey) return

  const primary = mac ? event.metaKey : event.ctrlKey
  const key = event.key.length === 1 ? event.key.toUpperCase() : event.key
  if (mac && primary && !event.shiftKey && key === 'Backspace') return 'Delete'
  if (mac && primary && event.shiftKey && key === 'Z') return 'Ctrl+Y'
  return `${primary ? 'Ctrl+' : ''}${event.shiftKey ? 'Shift+' : ''}${key}`
}

export function matchesShortcut(event: KeyboardEvent, shortcut: string): boolean {
  return shortcutKey(event) === shortcut
}

export function formatShortcut(shortcut?: string, mac = isMac): string {
  if (!shortcut || !mac) return shortcut ?? ''
  if (shortcut === 'Delete') return 'CMD+⌫'
  if (shortcut === 'Ctrl+Y') return 'CMD+Shift+Z'
  if (shortcut.startsWith('Ctrl+')) return `CMD+${shortcut.slice('Ctrl+'.length)}`
  return shortcut
}
