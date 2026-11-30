import { afterEach, describe, expect, it } from 'vitest'
import {
  BOT_MAIN_SESSION_ID,
  homeScope,
  modelopsScope,
  scopeHeaders,
} from '../../src/api/client'
import { parseChannelPrompt } from '../../src/agentic/channelPrompt'
import { mediaUrl } from '../../src/agentic/openui/actions'
import { definitions } from '../../src/agentic/openui/schema'
import { toolIcon, toolLabel } from '../../src/agentic/toolNames'
import { icons } from '../../src/app/icons'

afterEach(() => {
  for (const scope of [homeScope, modelopsScope]) {
    scope.runs.clear()
    scope.sessions.clear()
  }
})

describe('Personal Bot scope routing and tool labels', () => {
  it('always routes bot-main session requests to the home/bot scope even before runs exist', () => {
    expect(scopeHeaders(`/api/v1/agent/sessions/${BOT_MAIN_SESSION_ID}`)).toEqual({
      'X-Agent-Scope': 'home',
    })
    expect(scopeHeaders(`/api/v1/agent/sessions/${BOT_MAIN_SESSION_ID}/history`)).toEqual({
      'X-Agent-Scope': 'home',
    })
    expect(scopeHeaders('/api/v1/agent/sessions/project-session')).toEqual({})
  })

  it('maps every Personal Bot and Channel tool to a localized Chinese label and icon', () => {
    const botTools = [
      'read_bot_soul',
      'update_bot_soul',
      'list_known_projects',
      'inspect_project_overview',
      'read_task_conversation',
      'list_bot_delegations',
      'delegate_project_task',
      'delegate_cv_task',
      'cancel_delegated_task',
      'list_bot_schedules',
      'create_bot_schedule',
      'update_bot_schedule',
      'delete_bot_schedule',
      'list_bot_channels',
      'push_channel_message',
      'export_project_raster_preview',
      'view_project_image',
      'publish_file_artifact',
      'view_workspace_image',
      'export_observation_preview',
    ]
    for (const name of botTools) {
      expect(toolLabel(name)).not.toBe(name)
      expect(toolIcon(name)).toBeTruthy()
    }
  })

  it('supports artifact:<id> OpenUI media URLs and BotDelegations schema definition', () => {
    expect(mediaUrl('artifact:01M8N6C5S3EMKACBPEK1H3GVJ1')).toBe(
      '/api/v1/agent/artifacts/01M8N6C5S3EMKACBPEK1H3GVJ1/preview.png?max_side=1280',
    )
    expect(mediaUrl('attachment:01M8ATTACH1')).toBe(
      '/api/v1/agent/attachments/01M8ATTACH1/preview.png?max_side=1280',
    )
    expect(definitions.BotDelegations).toBeDefined()
  })

  it('parses WeChat inbound prompt prefixes cleanly and registers the WeChat SVG icon', () => {
    expect(parseChannelPrompt('[微信消息]\n2025邓州玉米实验有哪几期观测')).toEqual({
      channel: 'wechat',
      text: '2025邓州玉米实验有哪几期观测',
    })
    expect(
      parseChannelPrompt('[微信消息]\r\n> 引用前文：上期株高 78.4 cm\n帮我核查异常小区'),
    ).toEqual({
      channel: 'wechat',
      text: '> 引用前文：上期株高 78.4 cm\n帮我核查异常小区',
    })
    expect(parseChannelPrompt('普通桌面端对话提问')).toEqual({
      channel: null,
      text: '普通桌面端对话提问',
    })
    expect(icons.wechat).toContain('<svg')
    expect(icons.wechat).toContain('viewBox="0 0 24 24"')
  })
})
