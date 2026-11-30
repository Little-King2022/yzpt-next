export interface ParsedChannelPrompt {
  channel: 'wechat' | null
  text: string
}

const WECHAT_PROMPT_PREFIX = /^\[微信消息\][ \t]*\r?\n?/

export function parseChannelPrompt(raw: string | null | undefined): ParsedChannelPrompt {
  const input = String(raw ?? '')
  if (!input) return { channel: null, text: '' }
  if (WECHAT_PROMPT_PREFIX.test(input)) {
    return {
      channel: 'wechat',
      text: input.replace(WECHAT_PROMPT_PREFIX, '').trim(),
    }
  }
  return { channel: null, text: input }
}
