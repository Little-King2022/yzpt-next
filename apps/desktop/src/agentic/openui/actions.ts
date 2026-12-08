/** Framework-free helpers for OpenUI actions, media and the prompts they become (D-69). */
import type { ActionConfig } from '@openuidev/vue-lang'
import type { ComputedRef, InjectionKey } from 'vue'

export const OPENUI_SCOPE_KEY: InjectionKey<ComputedRef<string | undefined>> = Symbol('openui-scope')
export const OPENUI_VIEW_KEY: InjectionKey<ComputedRef<Record<string, unknown>>> = Symbol('openui-view')

/** Only application media references and inline images; no remote URLs. */
export function mediaUrl(src: unknown): string | null {
  if (typeof src !== 'string') return null
  if (/^data:image\/(png|jpeg|webp|gif);base64,/.test(src)) return src
  const attachment = /^attachment:([A-Za-z0-9_-]{1,64})$/.exec(src)
  if (attachment) return `/api/v1/agent/attachments/${attachment[1]}/preview.png?max_side=1280`
  const artifact = /^artifact:([A-Za-z0-9_-]{1,64})$/.exec(src)
  return artifact ? `/api/v1/agent/artifacts/${artifact[1]}/preview.png?max_side=1280` : null
}

/** Wrap a lone `@ToAssistant` / `@OpenUrl` step so its own message is sent, not the label. */
export function actionPlan(action: unknown): ActionConfig | undefined {
  if (!action || typeof action !== 'object') return undefined
  if ('steps' in action) return action as ActionConfig
  return 'type' in action ? ({ steps: [action] } as unknown as ActionConfig) : undefined
}

export const ACTION_PREFIX = '[OpenUI action]'
/** Runs recorded before D-69 carry A2UI action prompts; they still display as actions. */
const LEGACY_PREFIX = '[A2UI action]'

/**
 * Flatten the renderer's form state (`{form: {field: {value, componentType}}}`, or the same
 * without the form level) into `{field: value}`.
 */
export function formValues(state: Record<string, unknown> | undefined, formName?: string): Record<string, unknown> {
  if (!state || typeof state !== 'object') return {}
  const scoped = formName && state[formName] && typeof state[formName] === 'object' ? (state[formName] as Record<string, unknown>) : state
  const result: Record<string, unknown> = {}
  for (const [name, entry] of Object.entries(scoped)) {
    if (entry && typeof entry === 'object' && !Array.isArray(entry) && 'value' in entry)
      result[name] = (entry as { value: unknown }).value
  }
  return result
}

export interface ActionPrompt {
  message: string
  values?: Record<string, unknown>
}

/** The action a user took, from a prompt sent by an OpenUI (or legacy A2UI) surface. */
export function parseActionPrompt(text: string): ActionPrompt | null {
  const prefix = text.startsWith(ACTION_PREFIX) ? ACTION_PREFIX : text.startsWith(LEGACY_PREFIX) ? LEGACY_PREFIX : null
  if (!prefix) return null
  try {
    const value = JSON.parse(text.slice(prefix.length)) as {
      message?: unknown
      action?: unknown
      values?: unknown
      context?: unknown
    }
    const message = String(value.message ?? value.action ?? '')
    const values =
      value.values && typeof value.values === 'object'
        ? (value.values as Record<string, unknown>)
        : prefix === LEGACY_PREFIX && value.context && typeof value.context === 'object'
          ? (value.context as Record<string, unknown>)
          : undefined
    return message ? { message, values } : null
  } catch {
    return null
  }
}
