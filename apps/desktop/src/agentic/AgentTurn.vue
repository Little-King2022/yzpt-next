<script setup lang="ts">
import { computed, ref } from 'vue'
import type { AgentRun, Attachment } from '../stores/agent'
import type { Block, Transcript } from './agui'
import { t, format, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AgentMarkdown from '../agent/components/AgentMarkdown.vue'
import A2uiSurface from './A2uiSurface.vue'
import UserMessageActions from './UserMessageActions.vue'
import AttachmentChip from './AttachmentChip.vue'
import OfficeArtifact from './OfficeArtifact.vue'
import { useRuns } from '../stores/runs'
import { argumentHint, formatJson, toolIcon, toolLabel } from './toolNames'
import { formatDuration, parseTime, useNow } from './time'
import { useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import { useAgentic } from './workspace'
import DevTurnMeta from './DevTurnMeta.vue'
import { useDeveloper } from '../stores/developer'

const props = defineProps<{ run: AgentRun; transcript: Transcript }>()
const developer = useDeveloper()
const panel = useAgentic(),
  agent = useAgent(),
  workbench = useWorkbench()
const clock = useNow()
const runs = useRuns()
const officeArtifacts = computed(() => runs.artifacts.filter((item) =>
  item.run_id === props.run.id && /\.(docx|xlsx|pdf)$/i.test(String(item.path_rel || item.name || '')),
))

type Segment = { kind: 'steps'; id: string; blocks: Block[] } | { kind: 'block'; block: Block }
/** Consecutive reasoning/tool/sub-agent blocks form one step group on the run spine. */
const segments = computed<Segment[]>(() => {
  const result: Segment[] = []
  for (const block of props.transcript.blocks) {
    if (block.kind === 'text' && !block.text && !block.streaming) continue
    const step = block.kind === 'tool' || block.kind === 'reasoning' || block.kind === 'subagent' || block.kind === 'activity'
    const last = result.at(-1)
    if (step && last?.kind === 'steps') last.blocks.push(block)
    else if (step) result.push({ kind: 'steps', id: block.id, blocks: [block] })
    else result.push({ kind: 'block', block })
  }
  return result
})
const live = computed(() => props.transcript.status === 'running')
const answer = computed(() =>
  props.transcript.blocks
    .filter((block): block is Extract<Block, { kind: 'text' }> => block.kind === 'text')
    .map((block) => block.text)
    .join('\n\n'),
)
const open = ref<Record<string, boolean>>({})
const expanded = (id: string, blocks: Block[]) =>
  open.value[id] ?? (live.value && blocks.some((block) => isActive(block)))
function isActive(block: Block) {
  return (
    (block.kind === 'tool' && (block.status === 'running' || block.status === 'streaming')) ||
    (block.kind === 'reasoning' && block.streaming) ||
    (block.kind === 'subagent' && block.status === 'running')
  )
}
function summary(blocks: Block[]) {
  const tools = blocks.filter((block) => block.kind === 'tool') as Extract<Block, { kind: 'tool' }>[]
  const current = [...tools].reverse().find((block) => block.status !== 'done')
  if (current) return toolLabel(current.name)
  if (tools.length === 1) return toolLabel(tools[0].name)
  if (!tools.length)
    return blocks.some((block) => block.kind === 'reasoning')
      ? t('thinking')
      : blocks.some((block) => block.kind === 'subagent')
        ? t('agentToolDelegate')
        : activityLabel((blocks.find((block) => block.kind === 'activity') as Extract<Block, { kind: 'activity' }> | undefined)?.activityType || '')
  return format('stepCount', blocks.length)
}
function activityLabel(type: string) {
  if (type.includes('compaction')) return t('compaction')
  if (type.includes('project_open')) return t('activityProjectOpen')
  if (type.includes('enqueued')) return t('activityInput')
  if (type.includes('capability')) return t('activityCapability')
  if (type.includes('file')) return t('activityFile')
  return t('activityOther')
}
const activeBlock = (blocks: Block[]) => [...blocks].reverse().find(isActive)
function stepIcon(block: Block) {
  if (block.kind === 'tool') return toolIcon(block.name)
  if (block.kind === 'reasoning') return block.streaming ? 'thinking_orbit' : 'thinking_orbit_done'
  if (block.kind === 'subagent') return 'branch_fork'
  return 'sparkle'
}
function headIcon(blocks: Block[]) {
  const current = activeBlock(blocks)
  if (current) return stepIcon(current)
  if (failedSteps(blocks)) return 'error_circle'
  return blocks.length === 1 ? stepIcon(blocks[0]) : 'checkmark_circle'
}
/** The group title follows the step in progress; finished groups fall back to the summary. */
function headTitle(blocks: Block[]) {
  const current = activeBlock(blocks)
  if (current?.kind === 'tool') return format('doingStep', toolLabel(current.name))
  if (current?.kind === 'reasoning') return t('thinkingNow')
  if (current?.kind === 'subagent') return format('doingStep', t('agentToolDelegate'))
  return summary(blocks)
}
function tail(text: string) {
  const clean = text.replace(/[*_`#>]/g, ' ').replace(/\s+/g, ' ').trim()
  return clean.length > 48 ? '…' + clean.slice(-48) : clean
}
function headHint(blocks: Block[]) {
  const current = activeBlock(blocks)
  if (current?.kind === 'tool') return argumentHint(current.args)
  if (current?.kind === 'reasoning') return tail(current.text)
  if (current?.kind === 'subagent') return current.name
  return ''
}
const failedSteps = (blocks: Block[]) => blocks.some((block) => block.kind === 'tool' && block.status === 'error')
const copied = ref(false)
async function copyAnswer() {
  await navigator.clipboard.writeText(answer.value)
  copied.value = true
  setTimeout(() => (copied.value = false), 1400)
}
const refTypes: Record<string, TextKey> = {
  experiment: 'refExperiment',
  observation: 'refObservation',
  dataset: 'refDataset',
  field: 'refField',
  plot: 'refPlot',
  sensor: 'refSensor',
  attachment: 'refAttachment',
  artifact: 'refArtifact',
}
const statusTerminal = computed(() =>
  ['failed', 'cancelled', 'interrupted', 'budget_exhausted', 'paused'].includes(props.run.status),
)
const userText = computed(() => props.run.prompt)
const working = computed(() => live.value || ['queued', 'running', 'waiting_job'].includes(props.run.status))
/** Wall-clock time of this task: ticking while it runs, fixed once it has finished. */
const duration = computed(() => {
  const start = parseTime(props.run.created_at)
  const end = props.run.finished_at ? parseTime(props.run.finished_at) : working.value ? clock.value : null
  return start === null || end === null ? '' : formatDuration(end - start).replace(/\.\d+/g, '')
})
const canEdit = computed(() => !working.value && !agent.active && !agent.streaming && !agent.submitting)
const editing = ref(false),
  draft = ref('')
function startEdit() {
  draft.value = userText.value
  editing.value = true
}
async function resend() {
  const text = draft.value.trim()
  if (!text || !canEdit.value) return
  const sent = await workbench.perform(() => agent.submit(text, props.run))
  if (sent) editing.value = false
}
/** A2UI actions arrive as structured prompts; show them as the action the user took. */
const action = computed(() => {
  if (!userText.value.startsWith('[A2UI action]')) return null
  try {
    const value = JSON.parse(userText.value.slice('[A2UI action]'.length)) as {
      action: string
      context?: Record<string, unknown>
    }
    const values = Object.entries(value.context || {}).map(
      ([key, item]) => `${key}: ${Array.isArray(item) ? item.join(', ') : String(item)}`,
    )
    return { name: value.action, values }
  } catch {
    return null
  }
})
</script>
<template>
  <article class="turn" :data-run="run.id">
    <div class="user-block" :class="{ editing, 'has-attachments': run.attachments?.length, 'single-attachment': run.attachments?.length === 1 }">
    <div class="user-bubble agent-message user" :class="{ action: userText.startsWith('[A2UI action]'), editing }">
      <div v-if="editing" class="user-edit">
        <el-input v-model="draft" type="textarea" :autosize="{ minRows: 2, maxRows: 10 }" :aria-label="t('edit')" @keydown.escape="editing = false" />
        <div class="user-edit-actions">
          <button type="button" class="button" @click="editing = false">{{ t('cancel') }}</button>
          <button type="button" class="button primary" :disabled="!draft.trim() || !canEdit" @click="resend">{{ t('resend') }}</button>
        </div>
      </div>
      <p v-else-if="action" class="user-text action-text">
        <Icon name="checkmark_circle" :size="15" /><span>{{ t('surfaceAction') }}</span><strong>{{ action.name }}</strong>
        <span v-for="item in action.values" :key="item" class="action-value">{{ item }}</span>
      </p>
      <p v-else class="user-text">{{ userText }}</p>
      <ul v-if="run.references?.length" class="turn-context">
        <li v-for="item in run.references" :key="String(item.type) + item.id">
          <button type="button" class="context-token" @click="panel.openEntity(String(item.type), String(item.id))">
            <span>{{ t(refTypes[String(item.type)] || 'details') }}</span>{{ item.label }}
          </button>
        </li>
      </ul>
      <ul v-if="run.attachments?.length" class="turn-attachments">
        <AttachmentChip v-for="item in run.attachments" :key="String(item.id)"
          :item="{ id: String(item.id), name: String(item.name), kind: item.kind as Attachment['kind'], size_bytes: Number(item.size_bytes || 0), summary: String(item.summary || '') }"
          :name="String(item.name)" readonly @open="panel.openPreview({ kind: 'attachment', id: String(item.id) })" />
      </ul>
    </div>
    <UserMessageActions v-if="!editing" :time="run.created_at" :text="userText" :editable="!action" :can-edit="canEdit" @edit="startEdit" />
    </div>
    <div class="agent-block agent-message assistant" :class="{ live }" :aria-busy="live">
      <template v-for="segment in segments" :key="segment.kind === 'steps' ? 's' + segment.id : segment.block.kind + segment.block.id">
        <section
          v-if="segment.kind === 'steps'"
          class="spine"
          :class="{ open: expanded(segment.id, segment.blocks), failed: failedSteps(segment.blocks), live: segment.blocks.some(isActive) }"
        >
          <button
            type="button"
            class="spine-head"
            :aria-expanded="expanded(segment.id, segment.blocks)"
            @click="open[segment.id] = !expanded(segment.id, segment.blocks)"
          >
            <span class="head-icon" :class="{ live: segment.blocks.some(isActive), failed: failedSteps(segment.blocks) }"><Icon :name="headIcon(segment.blocks)" :size="14" /></span>
            <span class="spine-title">{{ headTitle(segment.blocks) }}</span>
            <span v-if="headHint(segment.blocks)" class="spine-hint">{{ headHint(segment.blocks) }}</span>
            <Icon name="chevron_down" :size="13" class="spine-chevron" />
          </button>
          <div class="spine-steps-wrap">
            <div class="spine-steps-inner">
              <ol class="spine-steps">
                <li v-for="block in segment.blocks" :key="block.kind + block.id" :class="['step', block.kind, 'status' in block ? block.status : '', { active: isActive(block) }]">
                  <span class="step-icon"><Icon :name="stepIcon(block)" :size="13" /></span>
                  <details v-if="block.kind === 'tool'" class="tool-activity" :data-tool="block.name" :class="{ failed: block.status === 'error', pending: block.status === 'running' || block.status === 'streaming' }">
                    <summary>
                      <span class="step-name">{{ toolLabel(block.name) }}</span>
                      <span class="step-hint">{{ argumentHint(block.args) }}</span>
                      <Icon v-if="block.status === 'error'" name="error_circle" :size="14" />
                      <button type="button" class="step-open" :aria-label="t('details')" :title="t('details')" @click.prevent="panel.openTask(run.id, block.id)"><Icon name="open" :size="13" /></button>
                    </summary>
                    <div class="step-io">
                      <span>{{ t('taskInput') }}</span><pre>{{ formatJson(block.args) }}</pre>
                      <template v-if="block.result"><span>{{ t('taskOutput') }}</span><pre>{{ formatJson(block.result).slice(0, 4000) }}</pre></template>
                    </div>
                  </details>
                  <details v-else-if="block.kind === 'reasoning'" class="reasoning" :open="block.streaming">
                    <summary><span class="step-name">{{ t('thinking') }}</span></summary>
                    <p>{{ block.text }}</p>
                  </details>
                  <button v-else-if="block.kind === 'subagent'" type="button" class="subagent-step" @click="panel.show('subagents')">
                    <span class="step-name">{{ t('agentToolDelegate') }}</span><span class="step-hint">{{ block.name }}</span>
                  </button>
                  <span v-else-if="block.kind === 'activity'" class="step-name muted">{{ activityLabel(block.activityType) }}</span>
                </li>
              </ol>
            </div>
          </div>
        </section>
        <AgentMarkdown v-else-if="segment.block.kind === 'text'" :text="segment.block.text" :copyable="false" :streaming="segment.block.streaming" :class="{ streaming: segment.block.streaming }" />
        <A2uiSurface v-else-if="segment.block.kind === 'surface'" :surface="segment.block.content" />
      </template>
      <div v-if="live && !transcript.blocks.length" class="thinking-pulse" role="status"><span class="spine-node" /><span class="thinking-label">{{ t('agentWorking') }}</span></div>
      <p v-if="transcript.error || (statusTerminal && run.message)" class="turn-error" role="alert">
        <Icon name="error_circle" :size="14" />{{ transcript.error || run.message }}
      </p>
      <div v-if="officeArtifacts.length" class="office-deliverables">
        <OfficeArtifact v-for="item in officeArtifacts" :key="String(item.id)" :artifact="item" />
      </div>
      <footer v-if="(!live && answer) || duration || developer.enabled" class="turn-actions">
        <button v-if="!live && answer" type="button" class="agent-icon-button" :aria-label="t(copied ? 'copied' : 'copy')" :title="t(copied ? 'copied' : 'copy')" @click="copyAnswer">
          <Icon :name="copied ? 'checkmark' : 'copy'" :size="15" />
        </button>
        <span v-if="statusTerminal && !live" class="status-tag" :class="run.status">{{ t(run.status as TextKey) }}</span>
        <span v-if="duration" class="turn-elapsed" :class="{ live: working }"><Icon name="history" :size="13" />{{ format('elapsedTime', duration) }}</span>
        <DevTurnMeta v-if="developer.enabled" :run="run" />
      </footer>
    </div>
  </article>
</template>
