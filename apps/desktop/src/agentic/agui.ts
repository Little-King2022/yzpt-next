/**
 * AG-UI 1.0 client for Agentic runs: a validating, replayable SSE reader and a pure reducer that
 * turns protocol events into the blocks the conversation and context panel render.
 */
import { EventType, type BaseEvent } from '@ag-ui/core'
import { EventSchemas } from '@ag-ui/core/schemas'
import { authorizedFetch } from '../api/client'

export type ToolStatus = 'streaming' | 'running' | 'done' | 'error' | 'approval'
export type Block =
  | { kind: 'text'; id: string; text: string; streaming: boolean }
  | { kind: 'reasoning'; id: string; text: string; streaming: boolean }
  | {
      kind: 'tool'
      id: string
      name: string
      args: string
      result?: string
      status: ToolStatus
    }
  | { kind: 'surface'; id: string; viewKey?: string; content: SurfaceContent }
  | { kind: 'surface-draft'; id: string; toolCallId: string; target: string; content: SurfaceContent }
  | { kind: 'code-change'; id: string; content: CodeChangeContent }
  | { kind: 'subagent'; id: string; name: string; status: 'running' | 'done' | 'error' }
  | { kind: 'activity'; id: string; activityType: string; content: Record<string, unknown> }

/** An OpenUI surface (D-69): a validated OpenUI Lang program, or a partial one while drafting. */
export interface SurfaceContent {
  surface_id: string
  run_id: string
  conversation_id?: string
  title?: string | null
  program: string
  actions: string[]
  deleted: boolean
  version: number
}

export interface CodeChangeContent {
  path: string
  diff: string
  truncated: boolean
  contentHash: string
  draftPath?: string
  editable?: boolean
  repairId?: string
  repairState?: string
  fileAction?: 'copy' | 'move' | 'delete'
  fileMode?: 'trash' | 'permanent'
}

export function codeChangeDraftPath(change: CodeChangeContent): string | undefined {
  if (change.editable === false || change.fileAction === 'delete') return undefined
  return change.draftPath || (change.repairId ? undefined : change.path)
}

export type TranscriptStatus = 'idle' | 'running' | 'finished' | 'error'
export interface Transcript {
  runId: string
  status: TranscriptStatus
  blocks: Block[]
  state: Record<string, unknown>
  error?: string
  usage?: unknown
  cursor: number
  invalidEvents: number
}

export function emptyTranscript(runId: string): Transcript {
  return { runId, status: 'idle', blocks: [], state: {}, cursor: 0, invalidEvents: 0 }
}

/** Reuse the stream reducer for the server's compact public event prefix. */
export function restoreTranscript(runId: string, cursor: number, events: Record<string, unknown>[]): Transcript {
  const value = emptyTranscript(runId)
  for (const source of events) {
    const event = parseEvent(JSON.stringify(source))
    if (event) applyEvent(value, event)
    else value.invalidEvents++
  }
  value.cursor = cursor
  return value
}

type Raw = Record<string, unknown> & { type: string }
/** Internal Harness bookkeeping that carries no user-facing progress. */
const HIDDEN_ACTIVITIES = new Set([
  'pydantic_ai_tool_availability_delta',
  'pydantic_ai_model_settings_delta',
])
const str = (value: unknown) => (typeof value === 'string' ? value : '')

interface BlockIndex {
  blocks: Block[]
  length: number
  positions: Map<Block['kind'], Map<string, number>>
  drafts: Set<number>
}

// Store positions rather than block objects: reading through t.blocks keeps Vue's proxy
// tracking intact, including when a plain transcript is subsequently made reactive.
const blockIndexes = new WeakMap<Transcript, BlockIndex>()

function indexBlock(index: BlockIndex, block: Block, position: number) {
  let kind = index.positions.get(block.kind)
  if (!kind) index.positions.set(block.kind, (kind = new Map()))
  // Array.find returns the first match, including legacy duplicate subagent starts.
  if (!kind.has(block.id)) kind.set(block.id, position)
  if (block.kind === 'surface-draft') index.drafts.add(position)
}

function blockIndex(t: Transcript): BlockIndex {
  let index = blockIndexes.get(t)
  if (!index || index.blocks !== t.blocks || index.length !== t.blocks.length) {
    index = { blocks: t.blocks, length: t.blocks.length, positions: new Map(), drafts: new Set() }
    for (let position = 0; position < t.blocks.length; position++)
      indexBlock(index, t.blocks[position], position)
    blockIndexes.set(t, index)
  }
  return index
}

function appendBlock(t: Transcript, block: Block) {
  const index = blockIndex(t)
  const position = t.blocks.length
  t.blocks.push(block)
  indexBlock(index, block, position)
  index.length = t.blocks.length
}

function find<K extends Block['kind']>(t: Transcript, kind: K, id: string) {
  const position = blockIndex(t).positions.get(kind)?.get(id)
  return (position === undefined ? undefined : t.blocks[position]) as
    | Extract<Block, { kind: K }>
    | undefined
}

/** Applies one AG-UI event. Mutates `t` in place so Vue reactivity tracks fine-grained edits. */
export function applyEvent(t: Transcript, event: Raw): void {
  switch (event.type) {
    case EventType.CUSTOM: {
      if (event.name !== 'yzpt.model_attempt_retracted') break
      const value = event.value as { messageIds?: unknown } | undefined
      if (!Array.isArray(value?.messageIds)) break
      const retracted = new Set<unknown>(value.messageIds)
      t.blocks = t.blocks.filter((block) =>
        (block.kind !== 'text' && block.kind !== 'reasoning') || !retracted.has(block.id),
      )
      break
    }
    case EventType.RUN_STARTED:
      t.status = 'running'
      t.error = undefined
      break
    case EventType.RUN_FINISHED: {
      t.status = 'finished'
      t.usage = event.usage
      // Tool calls that wait for the user's decision end the run as AG-UI interrupts.
      const outcome = event.outcome as { type?: string; interrupts?: { toolCallId?: unknown }[] } | undefined
      const awaiting = outcome?.type === 'interrupt'
        ? new Set((outcome.interrupts ?? []).map((item) => str(item.toolCallId)))
        : undefined
      closeStreaming(t, false, awaiting)
      break
    }
    case EventType.RUN_ERROR:
      t.status = 'error'
      t.error = str(event.message)
      closeStreaming(t, true)
      break
    case EventType.TEXT_MESSAGE_START:
      if (!find(t, 'text', str(event.messageId)))
        appendBlock(t, { kind: 'text', id: str(event.messageId), text: '', streaming: true })
      break
    case EventType.TEXT_MESSAGE_CONTENT: {
      const block = find(t, 'text', str(event.messageId))
      if (block) block.text += str(event.delta)
      else
        appendBlock(t, {
          kind: 'text',
          id: str(event.messageId),
          text: str(event.delta),
          streaming: true,
        })
      break
    }
    case EventType.TEXT_MESSAGE_END: {
      const block = find(t, 'text', str(event.messageId))
      if (block) block.streaming = false
      break
    }
    case EventType.REASONING_START:
    case EventType.REASONING_MESSAGE_START:
      if (!find(t, 'reasoning', str(event.messageId)))
        appendBlock(t, { kind: 'reasoning', id: str(event.messageId), text: '', streaming: true })
      break
    case EventType.REASONING_MESSAGE_CONTENT: {
      const block = find(t, 'reasoning', str(event.messageId))
      if (block) block.text += str(event.delta)
      break
    }
    case EventType.REASONING_MESSAGE_END:
    case EventType.REASONING_END: {
      const block = find(t, 'reasoning', str(event.messageId))
      if (block) block.streaming = false
      break
    }
    case EventType.TOOL_CALL_START:
      if (!find(t, 'tool', str(event.toolCallId)))
        appendBlock(t, {
          kind: 'tool',
          id: str(event.toolCallId),
          name: str(event.toolCallName),
          args: '',
          status: 'streaming',
        })
      break
    case EventType.TOOL_CALL_ARGS: {
      const block = find(t, 'tool', str(event.toolCallId))
      if (block) block.args += str(event.delta)
      break
    }
    case EventType.TOOL_CALL_END: {
      const block = find(t, 'tool', str(event.toolCallId))
      if (block && block.status === 'streaming') block.status = 'running'
      break
    }
    case EventType.TOOL_CALL_RESULT: {
      const block = find(t, 'tool', str(event.toolCallId))
      if (block) {
        block.result = str(event.content)
        block.status = toolFailed(block.result) ? 'error' : 'done'
      }
      removeDrafts(t, (draft) => draft.toolCallId === str(event.toolCallId))
      break
    }
    case EventType.STATE_SNAPSHOT:
      t.state = { ...((event.snapshot as Record<string, unknown>) || {}) }
      break
    case EventType.ACTIVITY_SNAPSHOT: {
      const id = str(event.messageId)
      const content = (event.content || {}) as Record<string, unknown>
      if (event.activityType === 'openui') {
        const surface = content as unknown as SurfaceContent
        const existing = find(t, 'surface', id)
        if (existing) existing.content = surface
        else {
          const index = t.blocks.findIndex((block) => block.kind === 'surface-draft' && block.target === surface.surface_id)
          if (index < 0) appendBlock(t, { kind: 'surface', id, content: surface })
          else {
            t.blocks.splice(index, 1, { kind: 'surface', id, viewKey: t.blocks[index].id, content: surface })
            blockIndexes.delete(t)
          }
        }
        removeDrafts(t, (draft) => draft.target === surface.surface_id)
      } else if (event.activityType === 'openui-draft') {
        const existing = find(t, 'surface-draft', id)
        const surface = content as unknown as SurfaceContent
        if (existing) existing.content = surface
        else appendBlock(t, { kind: 'surface-draft', id, content: surface,
          toolCallId: str(content.tool_call_id), target: str(content.target_surface_id) })
      } else if (event.activityType === 'yzpt.code_change') {
        if (typeof content.path !== 'string' || typeof content.diff !== 'string') break
        const { file_action: fileAction, mode: fileMode } = content
        // Older runs announced every opened application source; opening is not a change.
        if (!content.diff && content.truncated !== true && !content.repair_id && !fileAction && content.draft_path)
          break
        const change: CodeChangeContent = {
          path: content.path, diff: content.diff, truncated: content.truncated === true,
          contentHash: str(content.content_hash),
          draftPath: str(content.draft_path) || undefined,
          editable: typeof content.editable === 'boolean' ? content.editable : undefined,
          repairId: str(content.repair_id) || undefined,
          repairState: str(content.repair_state) || undefined,
          fileAction: fileAction === 'copy' || fileAction === 'move' || fileAction === 'delete' ? fileAction : undefined,
          fileMode: fileMode === 'trash' || fileMode === 'permanent' ? fileMode : undefined,
        }
        const existing = find(t, 'code-change', id)
        if (existing && event.replace !== false) existing.content = change
        else if (!existing) appendBlock(t, { kind: 'code-change', id, content: change })
      } else if (!HIDDEN_ACTIVITIES.has(str(event.activityType))) {
        const existing = find(t, 'activity', id)
        if (existing && event.replace !== false) existing.content = content
        else if (!existing)
          appendBlock(t, { kind: 'activity', id, activityType: str(event.activityType), content })
      }
      break
    }
    case EventType.SUBAGENT_STARTED:
      appendBlock(t, {
        kind: 'subagent',
        id: str(event.subagentRunId),
        name: str(event.name),
        status: 'running',
      })
      break
    case EventType.SUBAGENT_FINISHED:
    case EventType.SUBAGENT_ERROR: {
      const block = find(t, 'subagent', str(event.subagentRunId))
      if (block) block.status = event.type === EventType.SUBAGENT_FINISHED ? 'done' : 'error'
      break
    }
  }
}

/** A result object carrying a non-empty `error` (e.g. a rejected OpenUI program) is a failed step. */
function toolFailed(result: string) {
  try {
    const value = JSON.parse(result) as unknown
    return !!value && typeof value === 'object' && !Array.isArray(value) && !!(value as { error?: unknown }).error
  } catch {
    return false
  }
}

function removeDrafts(t: Transcript, matches: (draft: Extract<Block, { kind: 'surface-draft' }>) => boolean) {
  const drafts = blockIndex(t).drafts
  if (!drafts.size) return
  for (const position of [...drafts].reverse()) {
    const block = t.blocks[position]
    if (block.kind === 'surface-draft' && matches(block)) {
      t.blocks.splice(position, 1)
      blockIndexes.delete(t)
    }
  }
}

function closeStreaming(t: Transcript, failed = false, awaiting?: Set<string>) {
  removeDrafts(t, () => true)
  for (const block of t.blocks) {
    if ((block.kind === 'text' || block.kind === 'reasoning') && block.streaming)
      block.streaming = false
    if (block.kind === 'tool' && (block.status === 'streaming' || block.status === 'running'))
      block.status = awaiting?.has(block.id) ? 'approval' : failed ? 'error' : 'done'
  }
}

/** Validate with the official AG-UI schemas; invalid events are counted and skipped. */
export function parseEvent(data: string): Raw | null {
  try {
    const value = JSON.parse(data)
    const parsed = EventSchemas.safeParse(value)
    return parsed.success ? (value as Raw) : null
  } catch {
    return null
  }
}

/** Parse one SSE frame (`id:`/`data:` lines). Comments and unknown fields are ignored. */
export function parseFrame(frame: string): { id?: number; data?: string } {
  let id: number | undefined
  const data: string[] = []
  for (const line of frame.split(/\r?\n/)) {
    if (line.startsWith('id:')) id = Number(line.slice(3).trim())
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  return { id, data: data.length ? data.join('\n') : undefined }
}

/**
 * Streams a run from `t.cursor`. Resolves when the server closes the stream (terminal run) or
 * the signal aborts. Reconnecting later resumes after the durable cursor without duplicates.
 */
export async function followRun(t: Transcript, signal: AbortSignal, onUpdate?: () => void): Promise<void> {
  const response = await authorizedFetch(
    `/api/v1/agent/runs/${encodeURIComponent(t.runId)}/agui?after=${t.cursor}`,
    { signal, headers: { Accept: 'text/event-stream' } },
  )
  if (!response.ok || !response.body) throw new Error(`stream ${response.status}`)
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    let changed = false
    let index: number
    while ((index = buffer.search(/\r?\n\r?\n/)) >= 0) {
      const frame = buffer.slice(0, index)
      buffer = buffer.slice(index).replace(/^\r?\n\r?\n/, '')
      const { id, data } = parseFrame(frame)
      if (!data) continue
      if (id != null && Number.isFinite(id)) {
        if (id <= t.cursor) continue
        t.cursor = id
      }
      const event = parseEvent(data)
      if (event) applyEvent(t, event)
      else t.invalidEvents++
      changed = true
    }
    if (changed) onUpdate?.()
  }
}

export type { BaseEvent }
