export type WorkbenchMode = 'agentic' | 'classic'
export const MODE_KEY = 'yzpt.workbench.mode.v1'

/** Restores the saved mode; the pre-rename value `agent` maps to Agentic. */
export function initialMode(
  saved: string | null,
  layout: Record<string, unknown> | null,
): WorkbenchMode {
  if (saved === 'agent' || saved === 'agentic') return 'agentic'
  if (saved === 'classic') return saved
  return layout?.version === 2 || layout?.classic ? 'classic' : 'agentic'
}

export function submitsPrompt(
  event: Pick<KeyboardEvent, 'key' | 'shiftKey' | 'isComposing' | 'keyCode'>,
) {
  return event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229
}
