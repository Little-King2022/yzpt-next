import { describe, expect, it } from 'vitest'
import { botSidebarStatus } from '../../src/agentic/botSidebarStatus'

describe('personal Bot sidebar indicators', () => {
  it('shows no activity for idle, completed, paused or imported history', () => {
    expect(botSidebarStatus([
      { conversation_id: 'bot-main', status: 'completed', imported: false },
      { conversation_id: 'bot-main', status: 'paused', imported: false },
      { conversation_id: 'bot-main', status: 'running', imported: true },
    ], [])).toEqual({ working: false, attention: null, offline: false })
  })

  it.each(['queued', 'running', 'waiting_job'] as const)('indicates a live %s task', status => {
    expect(botSidebarStatus([{ conversation_id: 'bot-main', status, imported: false }], []).working).toBe(true)
    expect(botSidebarStatus([], [{ status }]).working).toBe(true)
  })

  it.each(['waiting_approval', 'waiting_input'] as const)('does not turn a %s task into work', status => {
    expect(botSidebarStatus([], [{ status }])).toMatchObject({ working: false, attention: status })
  })

  it('keeps a waiting task visible while another task works', () => {
    expect(botSidebarStatus([{ conversation_id: 'bot-main', status: 'waiting_input', imported: false }], [
      { status: 'running' }, { status: 'waiting_approval' },
    ])).toMatchObject({ working: true, attention: 'waiting_approval' })
  })

  it('ignores unrelated project tasks and disabled channels', () => {
    expect(botSidebarStatus([{ conversation_id: 'project-task', status: 'running', imported: false }], [], {
      enabled: false, connected: false,
    })).toEqual({ working: false, attention: null, offline: false })
    expect(botSidebarStatus([], [], { enabled: true, connected: false }).offline).toBe(true)
    expect(botSidebarStatus([], [], { enabled: true, connected: true }).offline).toBe(false)
  })
})
