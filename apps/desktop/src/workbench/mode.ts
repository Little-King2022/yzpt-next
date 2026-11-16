export type WorkbenchMode = 'agent' | 'classic'
export const MODE_KEY = 'yzpt.workbench.mode.v1'

export function initialMode(
  saved: string | null,
  layout: Record<string, unknown> | null,
): WorkbenchMode {
  if (saved === 'agent' || saved === 'classic') return saved
  return layout?.version === 2 || layout?.classic ? 'classic' : 'agent'
}

export function submitsPrompt(
  event: Pick<KeyboardEvent, 'key' | 'shiftKey' | 'isComposing' | 'keyCode'>,
) {
  return event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229
}
