import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { computed, reactive } from 'vue'

const fetchMock = vi.hoisted(() => vi.fn())
vi.mock('../../src/api/client', () => ({ authorizedFetch: fetchMock }))
import {
  applyEvent,
  codeChangeDraftPath,
  emptyTranscript,
  followRun,
  parseEvent,
  parseFrame,
  restoreTranscript,
  type Block,
} from '../../src/agentic/agui'
import { toolIcon, toolLabel } from '../../src/agentic/toolNames'

// Emitted by backend/tests/test_agentic_workspace.py through the real Harness and AG-UI encoder.
const fixture = readFileSync(resolve('tests/fixtures/pydantic-agui.sse'), 'utf8')

it('restores compact display events exactly like the full public event stream', () => {
  const fixture = JSON.parse(readFileSync(resolve('../../backend/tests/fixtures/display_events.json'), 'utf8'))
  const before = restoreTranscript('run', 199, fixture.events)
  const after = restoreTranscript('run', 199, fixture.compacted)
  expect(after).toEqual(before)
  applyEvent(after, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'late', delta: 'tail' })
  applyEvent(before, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'late', delta: 'tail' })
  expect(after).toEqual(before)
})

function stream(text: string, chunk = 97) {
  const bytes = new TextEncoder().encode(text)
  return new Response(
    new ReadableStream({
      start(controller) {
        for (let i = 0; i < bytes.length; i += chunk) controller.enqueue(bytes.slice(i, i + chunk))
        controller.close()
      },
    }),
    { headers: { 'content-type': 'text/event-stream' } },
  )
}

describe('AG-UI client', () => {
  it('keeps indexed blocks reactive across retraction, replacement and draft removal', () => {
    const transcript = reactive(emptyTranscript('run'))
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'shared', delta: 'first' })
    applyEvent(transcript, { type: 'REASONING_MESSAGE_START', messageId: 'shared' })
    applyEvent(transcript, { type: 'TOOL_CALL_START', toolCallId: 'shared', toolCallName: 'read_file' })
    const text = computed(() => transcript.blocks.find((block) => block.kind === 'text'))
    const visible = computed(() => text.value?.kind === 'text' ? text.value.text : '')
    expect(visible.value).toBe('first')
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'shared', delta: ' second' })
    expect(visible.value).toBe('first second')
    applyEvent(transcript, {
      type: 'ACTIVITY_SNAPSHOT', activityType: 'openui-draft', messageId: 'draft',
      content: { tool_call_id: 'shared', target_surface_id: 'surface' },
    })
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'later', delta: 'later' })
    applyEvent(transcript, { type: 'TOOL_CALL_RESULT', toolCallId: 'shared', content: '{}' })
    applyEvent(transcript, {
      type: 'CUSTOM', name: 'yzpt.model_attempt_retracted', value: { messageIds: ['shared'] },
    })
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'shared', delta: 'replacement' })
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'later', delta: ' updated' })
    expect(visible.value).toBe('later updated')
    expect(transcript.blocks).toEqual([
      { kind: 'tool', id: 'shared', name: 'read_file', args: '', result: '{}', status: 'done' },
      { kind: 'text', id: 'later', text: 'later updated', streaming: true },
      { kind: 'text', id: 'shared', text: 'replacement', streaming: true },
    ])
    transcript.blocks = JSON.parse(JSON.stringify(transcript.blocks))
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'later', delta: ' restored' })
    expect(visible.value).toBe('later updated restored')
  })

  it('preserves the first duplicate subagent and keeps a replaced draft indexed by its new kind', () => {
    const transcript = reactive(emptyTranscript('run'))
    for (const name of ['first', 'second'])
      applyEvent(transcript, { type: 'SUBAGENT_STARTED', subagentRunId: 'child', name })
    applyEvent(transcript, { type: 'SUBAGENT_FINISHED', subagentRunId: 'child' })
    expect(transcript.blocks.map((block) => 'status' in block && block.status)).toEqual(['done', 'running'])
    applyEvent(transcript, {
      type: 'ACTIVITY_SNAPSHOT', activityType: 'openui-draft', messageId: 'draft',
      content: { tool_call_id: 'tool', target_surface_id: 'surface' },
    })
    const surface = { surface_id: 'surface', program: 'root = Stack([])', version: 1 }
    applyEvent(transcript, { type: 'ACTIVITY_SNAPSHOT', activityType: 'openui', messageId: 'surface', content: surface })
    applyEvent(transcript, { type: 'ACTIVITY_SNAPSHOT', activityType: 'openui', messageId: 'surface', content: { ...surface, version: 2 } })
    expect(transcript.blocks.at(-1)).toMatchObject({ kind: 'surface', id: 'surface', viewKey: 'draft', content: { version: 2 } })
    expect(transcript.blocks).toHaveLength(3)
  })

  it('retracts only the failed model attempt before showing its replacement', () => {
    const transcript = emptyTranscript('run')
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'previous', delta: '已保存' })
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'draft', delta: '临时答复' })
    applyEvent(transcript, { type: 'REASONING_MESSAGE_START', messageId: 'thought' })
    applyEvent(transcript, { type: 'REASONING_MESSAGE_CONTENT', messageId: 'thought', delta: '临时思考' })
    const retraction = {
      type: 'CUSTOM', name: 'yzpt.model_attempt_retracted', value: { messageIds: ['draft', 'thought'] },
    }
    expect(parseEvent(JSON.stringify(retraction))).toMatchObject(retraction)
    applyEvent(transcript, retraction)
    applyEvent(transcript, retraction)
    applyEvent(transcript, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'retry', delta: '恢复成功' })
    expect(transcript.blocks.map((block) => block.id)).toEqual(['previous', 'retry'])
  })

  it('keeps a model retry as a replayable status in a successful run', () => {
    const transcript = emptyTranscript('run')
    applyEvent(transcript, { type: 'RUN_STARTED', threadId: 't', runId: 'run' })
    const snapshot = {
      type: 'ACTIVITY_SNAPSHOT', activityType: 'yzpt.model_retry', messageId: 'retry-1',
      content: { reason: 'timeout', retry: 1, max_retries: 3, delay_seconds: 0.5 },
    }
    const parsed = parseEvent(JSON.stringify(snapshot))
    expect(parsed).toMatchObject(snapshot)
    applyEvent(transcript, snapshot)
    applyEvent(transcript, snapshot)
    expect(transcript.status).toBe('running')
    applyEvent(transcript, { type: 'RUN_FINISHED', threadId: 't', runId: 'run' })
    expect(transcript.status).toBe('finished')
    expect(transcript.error).toBeUndefined()
    expect(transcript.blocks).toEqual([{
      kind: 'activity', id: 'retry-1', activityType: snapshot.activityType, content: snapshot.content,
    }])
    expect(toolLabel('read_cv_dataset_overview')).toBe('查看数据集样本概览')
    expect(toolLabel('await_jobs')).toBe('等待作业')
  })

  it('marks tool calls of an interrupt outcome as awaiting the user', () => {
    const transcript = emptyTranscript('run')
    for (const [id, name] of [['remove', 'delete_files'], ['list', 'list_files']]) {
      applyEvent(transcript, { type: 'TOOL_CALL_START', toolCallId: id, toolCallName: name })
      applyEvent(transcript, { type: 'TOOL_CALL_END', toolCallId: id })
    }
    applyEvent(transcript, {
      type: 'RUN_FINISHED', threadId: 't', runId: 'run',
      outcome: { type: 'interrupt', interrupts: [{ id: 'pyd_ai_remove', reason: 'tool_call', toolCallId: 'remove' }] },
    })
    const status = Object.fromEntries(transcript.blocks.map((block) => [block.id, 'status' in block && block.status]))
    expect(status).toEqual({ remove: 'approval', list: 'done' })
    expect(transcript.status).toBe('finished')
  })

  it('keeps deleted drafts read-only and distinguishes the two file removal modes', () => {
    const transcript = emptyTranscript('run')
    applyEvent(transcript, {
      type: 'ACTIVITY_SNAPSHOT',
      activityType: 'yzpt.code_change',
      messageId: 'draft-delete',
      content: { path: 'review.py', diff: '', file_action: 'delete', mode: 'trash' },
    })
    const block = transcript.blocks[0]
    expect(block).toMatchObject({ kind: 'code-change', content: { fileAction: 'delete', fileMode: 'trash' } })
    if (block.kind === 'code-change') expect(codeChangeDraftPath(block.content)).toBeUndefined()
    expect(toolLabel('delete_files', '{"paths":["review.py"]}')).toBe('移至回收站')
    expect(toolLabel('code_delete_file', { path: 'review.py', mode: 'permanent' })).toBe('永久删除文件')
    expect(toolIcon('code_delete_file')).toBe('delete')
  })

  it('does not show an opened application source as an empty code change', () => {
    const transcript = emptyTranscript('run')
    applyEvent(transcript, {
      type: 'ACTIVITY_SNAPSHOT',
      activityType: 'yzpt.code_change',
      messageId: 'opened-source',
      content: {
        path: 'backend/app/cv/service.py', draft_path: 'backend/app/cv/service.py', diff: '',
        truncated: false, operation: 'write', content_hash: 'e1', diagnostics: [],
      },
    })
    applyEvent(transcript, {
      type: 'ACTIVITY_SNAPSHOT',
      activityType: 'yzpt.code_change',
      messageId: 'edited-source',
      content: {
        path: 'backend/app/cv/service.py', diff: '@@ -1 +1 @@\n-a\n+b\n', truncated: false,
        operation: 'edit', content_hash: 'e2', diagnostics: [],
      },
    })
    expect(transcript.blocks.map((block) => block.id)).toEqual(['edited-source'])
  })

  it('replays archive diffs without treating backend paths as session drafts', () => {
    const transcript = emptyTranscript('run')
    const snapshot = {
      type: 'ACTIVITY_SNAPSHOT',
      activityType: 'yzpt.code_change',
      messageId: 'repair-patch',
      content: {
        path: 'backend/app/phenotyping/height.py', diff: '', truncated: true,
        repair_id: 'repair', repair_state: 'queued', editable: false,
      },
    }
    const parsed = parseEvent(JSON.stringify(snapshot))
    expect(parsed).not.toBeNull()
    applyEvent(transcript, parsed!)
    applyEvent(transcript, { ...snapshot, replace: true, content: { ...snapshot.content, repair_state: 'applied' } })
    expect(transcript.blocks).toHaveLength(1)
    const block = transcript.blocks[0]
    expect(block).toMatchObject({
      kind: 'code-change',
      content: { truncated: true, repairId: 'repair', repairState: 'applied', editable: false },
    })
    if (block.kind === 'code-change') expect(codeChangeDraftPath(block.content)).toBeUndefined()
  })

  it('removes cancelled drafts and replaces a successful preview in place', () => {
    const transcript = emptyTranscript('run')
    function preview(call: string) {
      applyEvent(transcript, {
        type: 'ACTIVITY_SNAPSHOT', activityType: 'openui-draft', messageId: 'draft:' + call,
        content: { tool_call_id: call, target_surface_id: 'result-table', program: 'root = Stack([' },
      })
    }
    preview('cancelled')
    applyEvent(transcript, { type: 'RUN_ERROR', message: '取消' })
    expect(transcript.blocks).toHaveLength(0)
    preview('completed')
    applyEvent(transcript, {
      type: 'ACTIVITY_SNAPSHOT', activityType: 'openui', messageId: 'openui:result-table',
      content: { surface_id: 'result-table', program: 'root = Stack([table])\ntable = Table([Col("A")], [[1]])' },
    })
    applyEvent(transcript, { type: 'TOOL_CALL_RESULT', toolCallId: 'completed', content: '{}' })
    expect(transcript.blocks).toHaveLength(1)
    expect(transcript.blocks[0]).toMatchObject({ kind: 'surface', viewKey: 'draft:completed' })
  })

  it('validates and reduces the real Harness stream into ordered blocks', () => {
    const transcript = emptyTranscript('run')
    for (const frame of fixture.split(/\r?\n\r?\n/)) {
      const { data } = parseFrame(frame)
      if (!data) continue
      const event = parseEvent(data)
      expect(event, data).not.toBeNull()
      applyEvent(transcript, event!)
    }
    expect(transcript.status).toBe('finished')
    const tool = transcript.blocks.find((block) => block.kind === 'tool') as Extract<Block, { kind: 'tool' }>
    expect(tool.name).toBe('read_observation')
    expect(tool.status).toBe('done')
    expect(JSON.parse(tool.args)).toHaveProperty('observation_id')
    expect(tool.result).toContain('测试观测')
    const text = transcript.blocks
      .filter((block) => block.kind === 'text')
      .map((block) => (block as Extract<Block, { kind: 'text' }>).text)
      .join('')
    expect(text).toContain('观测已读取')
    expect(transcript.blocks.findIndex((b) => b.kind === 'tool')).toBeLessThan(
      transcript.blocks.map((block) => block.kind).lastIndexOf('text'),
    )
  })

  it('follows from a durable cursor without duplicating replayed events', async () => {
    const transcript = emptyTranscript('run')
    fetchMock.mockResolvedValue(stream(fixture))
    await followRun(transcript, new AbortController().signal)
    const blocks = JSON.stringify(transcript.blocks)
    const cursor = transcript.cursor
    expect(cursor).toBeGreaterThan(0)
    fetchMock.mockResolvedValue(stream(fixture, 13))
    await followRun(transcript, new AbortController().signal)
    expect(JSON.stringify(transcript.blocks)).toBe(blocks)
    expect(fetchMock.mock.calls[1][0]).toContain(`after=${cursor}`)
  })

  it('notifies visible consumers once per received batch and ignores duplicate-only batches', async () => {
    const transcript = emptyTranscript('run')
    const onUpdate = vi.fn()
    const text = fixture.trimEnd() + '\n\n'
    fetchMock.mockResolvedValue(stream(text, new TextEncoder().encode(text).length))
    await followRun(transcript, new AbortController().signal, onUpdate)
    expect(onUpdate).toHaveBeenCalledOnce()
    onUpdate.mockClear()
    fetchMock.mockResolvedValue(stream(text, 97))
    await followRun(transcript, new AbortController().signal, onUpdate)
    expect(onUpdate).not.toHaveBeenCalled()
  })

  it('reconnects a completed turn to a patch appended to its durable transcript', async () => {
    const transcript = emptyTranscript('run')
    fetchMock.mockResolvedValueOnce(stream(fixture.trimEnd() + '\n\n'))
    await followRun(transcript, new AbortController().signal)
    expect(transcript.status).toBe('finished')
    const finishedCursor = transcript.cursor
    const completedBlocks = [...transcript.blocks]
    const event = {
      type: 'ACTIVITY_SNAPSHOT',
      activityType: 'yzpt.code_change',
      messageId: 'retroactive-patch',
      content: {
        path: 'backend/app/phenotyping/height.py',
        diff: '',
        truncated: true,
        repair_id: 'archived',
        repair_state: 'applied',
        editable: false,
      },
    }
    fetchMock.mockResolvedValueOnce(stream(`id: ${finishedCursor + 1}\ndata: ${JSON.stringify(event)}\n\n`))
    await followRun(transcript, new AbortController().signal)
    expect(fetchMock.mock.lastCall?.[0]).toContain(`after=${finishedCursor}`)
    expect(transcript.status).toBe('finished')
    expect(transcript.blocks.slice(0, -1)).toEqual(completedBlocks)
    expect(transcript.blocks.at(-1)).toMatchObject({
      kind: 'code-change', content: { repairId: 'archived', repairState: 'applied', editable: false },
    })
  })

  it('skips events that fail the official schema instead of corrupting state', () => {
    expect(parseEvent('{"type":"TEXT_MESSAGE_CONTENT","messageId":"m"}')).toBeNull()
    expect(parseEvent('not json')).toBeNull()
    expect(parseEvent('{"type":"RUN_ERROR","message":"模型服务请求失败"}')).not.toBeNull()
  })

  it('renders provider reasoning in a separate block from the answer', () => {
    const transcript = emptyTranscript('run')
    for (const event of [
      { type: 'REASONING_START', messageId: 'reasoning' },
      { type: 'REASONING_MESSAGE_START', messageId: 'reasoning', role: 'reasoning' },
      { type: 'REASONING_MESSAGE_CONTENT', messageId: 'reasoning', delta: '先核对' },
      { type: 'REASONING_MESSAGE_CONTENT', messageId: 'reasoning', delta: '输入' },
      { type: 'REASONING_MESSAGE_END', messageId: 'reasoning' },
      { type: 'REASONING_END', messageId: 'reasoning' },
      { type: 'TEXT_MESSAGE_START', messageId: 'answer', role: 'assistant' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'answer', delta: '分析已完成' },
      { type: 'TEXT_MESSAGE_END', messageId: 'answer' },
    ]) {
      const parsed = parseEvent(JSON.stringify(event))
      expect(parsed).not.toBeNull()
      applyEvent(transcript, parsed!)
    }
    expect(transcript.blocks).toEqual([
      { kind: 'reasoning', id: 'reasoning', text: '先核对输入', streaming: false },
      { kind: 'text', id: 'answer', text: '分析已完成', streaming: false },
    ])
  })

  it('closes streaming parts and records the classified error on RUN_ERROR', () => {
    const transcript = emptyTranscript('run')
    applyEvent(transcript, { type: 'RUN_STARTED', threadId: 't', runId: 'run' })
    applyEvent(transcript, { type: 'TOOL_CALL_START', toolCallId: 'c', toolCallName: 'execute_native' })
    applyEvent(transcript, { type: 'RUN_ERROR', message: '模型服务请求失败' })
    expect(transcript.status).toBe('error')
    expect(transcript.error).toBe('模型服务请求失败')
    expect((transcript.blocks[0] as Extract<Block, { kind: 'tool' }>).status).toBe('error')
  })

  it('marks a tool result carrying an error (rejected OpenUI program) as a failed step', () => {
    const transcript = emptyTranscript('run')
    applyEvent(transcript, { type: 'TOOL_CALL_START', toolCallId: 'u', toolCallName: 'render_ui' })
    applyEvent(transcript, { type: 'TOOL_CALL_END', toolCallId: 'u' })
    applyEvent(transcript, {
      type: 'TOOL_CALL_RESULT',
      messageId: 'm',
      toolCallId: 'u',
      content: JSON.stringify({ rendered: [], error: 'Invalid OpenUI program: root: no-root' }),
    })
    applyEvent(transcript, { type: 'TOOL_CALL_START', toolCallId: 'v', toolCallName: 'render_ui' })
    applyEvent(transcript, { type: 'TOOL_CALL_RESULT', messageId: 'n', toolCallId: 'v', content: '{"rendered":[{"surfaceId":"s"}]}' })
    expect(transcript.blocks.map((block) => 'status' in block && block.status)).toEqual(['error', 'done'])
  })

  it('upserts OpenUI surfaces and tracks sub-agents and plan state', () => {
    const transcript = emptyTranscript('run')
    const surface = { surface_id: 's', version: 1, program: 'root = Stack([])', actions: [] }
    applyEvent(transcript, { type: 'ACTIVITY_SNAPSHOT', messageId: 'openui:s', activityType: 'openui', content: surface })
    applyEvent(transcript, { type: 'ACTIVITY_SNAPSHOT', messageId: 'openui:s', activityType: 'openui', content: { ...surface, version: 2 } })
    applyEvent(transcript, { type: 'SUBAGENT_STARTED', subagentRunId: 'child', name: '检查' })
    applyEvent(transcript, { type: 'SUBAGENT_FINISHED', subagentRunId: 'child' })
    applyEvent(transcript, { type: 'STATE_SNAPSHOT', snapshot: { plan: { version: 3 } } })
    expect(transcript.blocks.filter((b) => b.kind === 'surface')).toHaveLength(1)
    expect((transcript.blocks[0] as Extract<Block, { kind: 'surface' }>).content.version).toBe(2)
    expect(transcript.blocks.find((b) => b.kind === 'subagent')).toMatchObject({ status: 'done' })
    expect(transcript.state).toEqual({ plan: { version: 3 } })
  })
})
