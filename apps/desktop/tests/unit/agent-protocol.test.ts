import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { effectScope } from 'vue'
import { useChat } from '@ai-sdk/vue'
import { DefaultChatTransport, isToolUIPart, type UIMessage } from 'ai'
import { expect, it } from 'vitest'

it('consumes real Pydantic sdk7 tool/text SSE with the installed Vue SDK', async () => {
  // This fixture is emitted by backend/tests/test_agent_runtime.py, never by the product.
  const fixture = readFileSync(resolve('tests/fixtures/pydantic-sdk7.sse'), 'utf8')
  const scope = effectScope()
  const chat = scope.run(() =>
    useChat<UIMessage>({
      transport: new DefaultChatTransport({
        fetch: async () =>
          new Response(fixture, {
            headers: { 'content-type': 'text/event-stream', 'x-vercel-ai-ui-message-stream': 'v1' },
          }),
      }),
    }),
  )!
  try {
    await chat.sendMessage({ text: '读取观测' })
    expect(chat.error.value).toBeUndefined()
    expect(chat.status.value).toBe('ready')
    const assistant = chat.messages.value.find((message) => message.role === 'assistant')!
    const tool = assistant.parts.find(isToolUIPart)!
    expect(tool.state).toBe('output-available')
    expect(tool.input).toHaveProperty('observation_id')
    if (tool.state === 'output-available') {
      expect(tool.output).toMatchObject({ name: '测试观测', dataset_count: 0 })
    }
    expect(
      assistant.parts
        .filter((part) => part.type === 'text')
        .map((part) => part.text)
        .join(''),
    ).toContain('已读取测试观测')
  } finally {
    scope.stop()
  }
})
