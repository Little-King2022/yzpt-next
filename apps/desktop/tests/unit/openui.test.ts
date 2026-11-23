import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createParser, type LibraryJSONSchema } from '@openuidev/lang-core'
import { describe, expect, it } from 'vitest'
import { actionPlan, formValues, mediaUrl, parseActionPrompt } from '../../src/agentic/openui/actions'
import { ROOT, buildSpec, promptOptions } from '../../src/agentic/openui/schema'

const stored = JSON.parse(readFileSync(resolve(__dirname, '../../../../resources/openui/library.json'), 'utf8'))
const built = buildSpec()
const parser = () => createParser((built.spec as unknown as { schema: LibraryJSONSchema }).schema, ROOT)

function clean(program: string) {
  const result = parser().parse(program)
  const ok =
    !!result.root &&
    !result.meta.incomplete &&
    !result.meta.errors.length &&
    !result.meta.unresolved.length &&
    !result.meta.orphaned.length
  return { result, ok }
}

describe('OpenUI library contract', () => {
  it('matches the generated prompt and spec the backend reads', () => {
    // Regenerate with: node resources/tools/generate_openui.mjs
    expect(stored.prompt).toBe(built.prompt)
    expect(stored.spec).toEqual(JSON.parse(JSON.stringify(built.spec)))
    expect(stored.root).toBe(ROOT)
  })

  it('parses every prompt example without errors', () => {
    for (const example of promptOptions.examples) expect(clean(example).ok).toBe(true)
  })

  it('parses programs in the form the backend serializes', () => {
    const program = [
      'root = Stack([table, link0, ok])',
      'table = Table([Col("性状"), Col("来源", null, "link")], [["株高", "https://example.org/a"], ["叶面积", null]])',
      'link0 = ClassicLink("map", "ws", "地图", null, "obs-1")',
      'ok = Button("确认", @ToAssistant("确认", "{\\"action\\": \\"ok\\"}"))',
    ].join('\n')
    const { result, ok } = clean(program)
    expect(result.meta.errors).toEqual([])
    expect(ok).toBe(true)
    expect(result.root?.typeName).toBe('Stack')
  })

  it('reports unknown components and missing arguments', () => {
    const errors = parser()
      .parse('root = Stack([a, b])\na = Chart("x")\nb = Metric()')
      .meta.errors.map((item) => item.code)
    expect(errors).toEqual(expect.arrayContaining(['unknown-component', 'missing-required']))
  })
})

describe('OpenUI actions', () => {
  it('wraps a lone step so its own message is sent', () => {
    expect(actionPlan({ type: 'continue_conversation', message: 'm' })).toEqual({
      steps: [{ type: 'continue_conversation', message: 'm' }],
    })
    expect(actionPlan({ steps: [] })).toEqual({ steps: [] })
    expect(actionPlan(undefined)).toBeUndefined()
  })

  it('flattens form state for the action request', () => {
    const state = {
      trait: { name: { value: '株高', componentType: 'TextField' }, n: { value: 3, componentType: 'Slider' } },
    }
    expect(formValues(state, 'trait')).toEqual({ name: '株高', n: 3 })
    expect(formValues({ x: { value: true, componentType: 'Checkbox' } })).toEqual({ x: true })
    expect(formValues(undefined)).toEqual({})
  })

  it('shows OpenUI and legacy A2UI action prompts as actions', () => {
    expect(parseActionPrompt('[OpenUI action]\n{"surfaceId":"s","message":"导出","values":{"n":1}}')).toEqual({
      message: '导出',
      values: { n: 1 },
    })
    expect(parseActionPrompt('[A2UI action]\n{"action":"ok","context":{"k":1}}')).toEqual({
      message: 'ok',
      values: { k: 1 },
    })
    expect(parseActionPrompt('普通消息')).toBeNull()
  })

  it('loads only application media and inline images', () => {
    expect(mediaUrl('https://tracker.example/p.png')).toBeNull()
    expect(mediaUrl('attachment:ABC123')).toContain('/api/v1/agent/attachments/ABC123/preview.png')
    expect(mediaUrl('data:image/png;base64,AAAA')).toMatch(/^data:image\/png/)
  })
})
