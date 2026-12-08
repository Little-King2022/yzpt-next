import { computed, reactive } from 'vue'
import { describe, expect, it } from 'vitest'
import { argumentHint, formatJson, toolPresentation } from '../../src/agentic/toolNames'

describe('tool presentation', () => {
  it('reuses unchanged payloads and keeps streamed and corrected content reactive', () => {
    const block = reactive({ args: '{"path":', result: undefined as string | undefined })
    const visible = computed(() => toolPresentation(block))
    expect(visible.value).toMatchObject({ input: '{"path":', hint: '', output: '' })
    const partial = visible.value
    expect(toolPresentation(block)).toBe(partial)
    block.args = '{"path":"中文 路径.txt"}'
    expect(visible.value.input).toBe(formatJson(block.args))
    expect(visible.value.hint).toBe(argumentHint(block.args))
    block.result = JSON.stringify({ text: '内容'.repeat(3000) })
    expect(visible.value.output).toBe(formatJson(block.result).slice(0, 4000))
    const complete = visible.value
    expect(toolPresentation(block)).toBe(complete)
    block.result = '{"error":"更正后的错误"}'
    expect(visible.value.output).toBe(formatJson(block.result))
    expect(visible.value.input).toBe(complete.input)
  })
})
