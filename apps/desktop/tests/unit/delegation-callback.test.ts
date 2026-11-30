import { describe, expect, it } from 'vitest'
import { goalTitle, parseDelegationCallback } from '../../src/agentic/delegationCallback'

const goal = [
  '生成一张"第3期 vs 第4期 RGB 带小区标注对比图"，供发微信使用。要求：',
  '1. 输入（项目内已存在的预览图，只读，勿修改原图）：',
  '   - 左图（第3期）：results/previews/a.jpg（991×1600）',
  '   - 右图（第4期）：results/previews/b.jpg（966×1600）',
].join('\n')

function prompt(summary: string, evidence = '') {
  return (
    '[委派任务回调 · test_project]\n' +
    `- 委派目标：${goal}\n` +
    '- 当前状态：completed\n' +
    '- 会话 ID：01M8NE1M435KBNZNZ8T8X0SVCB\n' +
    `- 下层 Agent 返回摘要：\n${summary}${evidence}\n\n` +
    '请基于真实返回结果向用户作简明汇报（……）。'
  )
}

describe('delegation callback prompt', () => {
  it('extracts structured fields and drops the model-facing instruction', () => {
    const evidence =
      '\n- 下层 Agent 渲染的 OpenUI 界面内容：\n  - [对比图]\n```openui\nroot = Card([])\n```' +
      '\n- 下层 Agent 登记的公开成果（如需随本次回复一并展示并推送到微信，请调用 `publish_project_deliverable` 传入 `artifact_id`）：\n' +
      '  - artifact_id=`01ART` | 名称=对比.jpg | 路径=results/previews/对比.jpg'
    const parsed = parseDelegationCallback(prompt('对比图已生成并发布：\n- 当前状态：示例行\n- 尺寸 1932×1600', evidence))
    expect(parsed).not.toBeNull()
    expect(parsed!.project).toBe('test_project')
    expect(parsed!.status).toBe('completed')
    expect(parsed!.conversationId).toBe('01M8NE1M435KBNZNZ8T8X0SVCB')
    expect(parsed!.goal).toBe(goal)
    expect(parsed!.title).toBe('生成一张"第3期 vs 第4期 RGB 带小区标注对比图"，供发微信使用')
    expect(parsed!.summary).toBe('对比图已生成并发布：\n- 当前状态：示例行\n- 尺寸 1932×1600')
    expect(parsed!.surfaces).toEqual(['对比图'])
    expect(parsed!.artifacts).toEqual([{ id: '01ART', name: '对比.jpg', path: 'results/previews/对比.jpg' }])
  })

  it('treats the placeholder summary as empty and ignores ordinary prompts', () => {
    expect(parseDelegationCallback(prompt('（无纯文本摘要，详见下方界面或产物）'))!.summary).toBe('')
    expect(parseDelegationCallback('帮我看看 [委派任务回调 · x]')).toBeNull()
    expect(parseDelegationCallback(null)).toBeNull()
  })

  it('uses the first goal line as the title', () => {
    expect(goalTitle('\n“统计株高”\n细节')).toBe('统计株高')
  })
})
