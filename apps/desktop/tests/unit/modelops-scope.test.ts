import { afterEach, expect, it } from 'vitest'
import { homeScope, modelopsScope, scopeHeader, scopeHeaders } from '../../src/api/client'
import { modelopsZh, mtOr } from '../../src/modelops/zh-CN'

afterEach(() => {
  for (const scope of [homeScope, modelopsScope]) {
    scope.runs.clear()
    scope.sessions.clear()
  }
})

it('routes model-workshop runs and sessions to the modelops runtime', () => {
  modelopsScope.runs.add('run-cv')
  modelopsScope.sessions.add('chat-cv')
  homeScope.sessions.add('chat-home')
  expect(scopeHeaders('/api/v1/agent/runs/run-cv/stream')).toEqual({ 'X-Agent-Scope': 'modelops' })
  expect(scopeHeaders('/api/v1/agent/runs/run-cv/openui/ui-reg/actions')).toEqual({
    'X-Agent-Scope': 'modelops',
  })
  expect(scopeHeaders('/api/v1/agent/sessions/chat-cv')).toEqual({ 'X-Agent-Scope': 'modelops' })
  expect(scopeHeaders('/api/v1/agent/sessions/chat-home')).toEqual({ 'X-Agent-Scope': 'home' })
  expect(scopeHeaders('/api/v1/agent/runs/other')).toEqual({})
  expect(scopeHeader('modelops')).toEqual({ 'X-Agent-Scope': 'modelops' })
  expect(scopeHeader(null)).toEqual({})
})

it('labels every backend stage and task type in Chinese', () => {
  for (const key of [
    'search',
    'applicability',
    'annotation_spec',
    'annotation',
    'training',
    'evaluation',
    'registration',
    'monitoring',
    'object_detection',
    'instance_segmentation',
    'semantic_segmentation',
    'image_classification',
  ])
    expect(modelopsZh).toHaveProperty(key)
  expect(mtOr('unknown_value')).toBe('unknown_value')
})
