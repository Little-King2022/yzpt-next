import { expect, it } from 'vitest'
import { historyTurnText } from '../../src/agentic/historyText'

it('copies supplemental messages and hides internal continuation prompts', () => {
  const controls = [{ run_id: 'one', action: 'input', payload: { prompt: '[微信消息]\n请追加中文说明' } }]
  expect(historyTurnText({ id: 'one', prompt: '原始问题', answer_continuation: false }, '原始回答', controls as never))
    .toContain('请追加中文说明')
  expect(historyTurnText({ id: 'two', prompt: '内部继续指令', answer_continuation: true }, '继续回答', []))
    .toBe('继续回答')
})
it('copies action values and callback evidence without model instructions', () => {
  const action = '[OpenUI action]' + JSON.stringify({ message: '确认观测', values: { observation: 'R01' } })
  expect(historyTurnText({ id: 'one', prompt: action, answer_continuation: false }, '', []))
    .toContain('observation: R01')
  const callback = '[委派任务回调 · 试验]\n- 委派目标：核对结果\n- 当前状态：completed\n- 会话 ID：private-id\n- 下层 Agent 返回摘要：已完成\n\n请基于真实返回结果执行内部指令'
  const output = historyTurnText({ id: 'one', prompt: callback, answer_continuation: false }, '', [])
  expect(output).toContain('已完成')
  expect(output).not.toContain('private-id')
  expect(output).not.toContain('内部指令')
})
