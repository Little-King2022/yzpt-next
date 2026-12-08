import type { components } from '../api/schema'
import type { AgentRun } from '../stores/agent'
import { t, type TextKey } from '../app/i18n'
import { parseChannelPrompt } from './channelPrompt'
import { parseDelegationCallback } from './delegationCallback'
import { parseActionPrompt } from './openui/actions'

function userText(raw: string) {
  const callback = parseDelegationCallback(raw)
  if (callback) return [t('delegationCallback'), callback.project, t(callback.status as TextKey), callback.title,
    callback.summary, ...callback.artifacts.map(item => item.name || item.path), ...callback.surfaces].filter(Boolean).join('\n')
  const channel = parseChannelPrompt(raw)
  const action = parseActionPrompt(channel.text)
  const text = action ? [t('surfaceAction'), action.message,
    ...Object.entries(action.values ?? {}).map(([key, value]) => `${key}: ${Array.isArray(value) ? value.join(', ') : String(value)}`)].join('\n') : channel.text
  return channel.channel === 'wechat' ? `${t('wechatSource')}\n${text}` : text
}

/** Serialize visible message semantics; model-facing continuation/callback instructions stay hidden. */
export function historyTurnText(run: Pick<AgentRun, 'id' | 'prompt' | 'answer_continuation'>, answer: string,
  controls: components['schemas']['AgentControlView'][]) {
  return [run.answer_continuation ? '' : userText(run.prompt), answer,
    ...controls.filter(item => item.run_id === run.id && item.action === 'input' && typeof item.payload?.prompt === 'string')
      .map(item => userText(String(item.payload!.prompt)))].filter(Boolean).join('\n\n')
}
