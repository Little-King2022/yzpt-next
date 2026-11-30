/**
 * Parses the Bot's delegation-callback prompt (written by `bot_service._deliver_delegation_outcome`)
 * so the turn can render a structured result card instead of the raw model-facing text.
 */
export interface DelegationCallbackArtifact {
  id: string
  name: string
  path: string
}

export interface DelegationCallback {
  project: string
  goal: string
  title: string
  status: string
  conversationId: string
  summary: string
  surfaces: string[]
  artifacts: DelegationCallbackArtifact[]
}

const HEADER = /^\[委派任务回调 · ([^\]\n]*)\][ \t]*\r?\n/
const GOAL = '- 委派目标：'
const STATUS = '\n- 当前状态：'
const CONVERSATION = '\n- 会话 ID：'
const SUMMARY = '\n- 下层 Agent 返回摘要：'
const SURFACES = '\n- 下层 Agent 渲染的 OpenUI 界面内容：'
const ARTIFACTS = '\n- 下层 Agent 登记的公开成果'
const INSTRUCTION = '\n\n请基于真实返回结果'
const EMPTY_SUMMARY = '（无纯文本摘要，详见下方界面或产物）'

function lineAfter(text: string, marker: string) {
  const start = text.indexOf(marker)
  if (start < 0) return ''
  const rest = text.slice(start + marker.length)
  const end = rest.indexOf('\n')
  return (end < 0 ? rest : rest.slice(0, end)).trim()
}

export function goalTitle(goal: string) {
  const first = goal.split(/\r?\n/).map((line) => line.trim()).find(Boolean) ?? ''
  return first.replace(/[，。,:：；;]?\s*(要求|需要|具体)?[:：]?$/, '').replace(/^["“](.*)["”]$/, '$1')
}

export function parseDelegationCallback(raw: string | null | undefined): DelegationCallback | null {
  const input = String(raw ?? '').replace(/\r\n/g, '\n')
  const header = HEADER.exec(input)
  if (!header) return null
  let body = input.slice(header[0].length)
  const instruction = body.lastIndexOf(INSTRUCTION)
  if (instruction >= 0) body = body.slice(0, instruction)

  const statusAt = body.indexOf(STATUS)
  const goal = (statusAt >= 0 ? body.slice(0, statusAt) : body).replace(GOAL, '').trim()
  const tail = statusAt >= 0 ? body.slice(statusAt) : ''

  // Evidence sections follow the free-form summary; search from the end so summary text cannot split them.
  const artifactsAt = tail.lastIndexOf(ARTIFACTS)
  const surfacesAt = tail.lastIndexOf(SURFACES)
  const summaryAt = tail.indexOf(SUMMARY)
  const evidenceStarts = [artifactsAt, surfacesAt].filter((at) => at > summaryAt)
  const summaryEnd = evidenceStarts.length ? Math.min(...evidenceStarts) : tail.length
  const summary = summaryAt >= 0
    ? tail.slice(summaryAt + SUMMARY.length, summaryEnd).trim()
    : ''

  const artifacts: DelegationCallbackArtifact[] = []
  if (artifactsAt > summaryAt) {
    const block = tail.slice(artifactsAt, surfacesAt > artifactsAt ? surfacesAt : undefined)
    for (const match of block.matchAll(/artifact_id=`([^`]+)`\s*\|\s*名称=([^|\n]*)\|\s*路径=([^\n]*)/g)) {
      artifacts.push({ id: match[1].trim(), name: match[2].trim(), path: match[3].trim() })
    }
  }
  const surfaces: string[] = []
  if (surfacesAt > summaryAt) {
    const block = tail.slice(surfacesAt, artifactsAt > surfacesAt ? artifactsAt : undefined)
    for (const match of block.matchAll(/^ {2}- \[([^\]\n]*)\]$/gm)) surfaces.push(match[1].trim())
  }

  return {
    project: header[1].trim(),
    goal,
    title: goalTitle(goal),
    status: lineAfter(tail, STATUS.trimStart()),
    conversationId: lineAfter(tail, CONVERSATION.trimStart()),
    summary: summary === EMPTY_SUMMARY ? '' : summary,
    surfaces,
    artifacts,
  }
}
