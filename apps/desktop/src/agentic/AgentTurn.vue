<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { AgentRun, Attachment } from '../stores/agent'
import type { Block, Transcript } from './agui'
import { homeScope, modelopsScope } from '../api/client'
import { t, format, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AgentMarkdown from '../agent/components/AgentMarkdown.vue'
import OpenUiSurface from './OpenUiSurface.vue'
import { parseActionPrompt } from './openui/actions'
import { parseChannelPrompt } from './channelPrompt'
import { parseDelegationCallback } from './delegationCallback'
import DelegationCallbackCard from './DelegationCallbackCard.vue'
import UserMessageActions from './UserMessageActions.vue'
import AttachmentChip from './AttachmentChip.vue'
import AuthorizedImage from './AuthorizedImage.vue'
import OfficeArtifact from './OfficeArtifact.vue'
import { useRuns } from '../stores/runs'
import { argumentHint, toolIcon, toolLabel, toolPresentation } from './toolNames'
import { formatDuration, parseTime, useNow } from './time'
import { BOT_CONVERSATION_ID, useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import { useModelops } from '../stores/modelops'
import { useAgentic } from './workspace'
import DevTurnMeta from './DevTurnMeta.vue'
import { useDeveloper } from '../stores/developer'
import { confirmAction } from '../app/confirm'
import { spokenText, useReadAloud } from './readAloud'
import WebSiteIcon from './WebSiteIcon.vue'
import CodeChange from './CodeChange.vue'
import RepairProgress from './RepairProgress.vue'
import ApprovalCard from './ApprovalCard.vue'
import { webSources } from './webSources'
import CvTurnMonitor from '../modelops/CvTurnMonitor.vue'
import ImageStudyResultCard from '../modelops/ImageStudyResultCard.vue'
import { completedImageStudyIds, extractTurnJobIds, isSoloAwaitJobsSegment } from '../modelops/turnMonitor'

const props = defineProps<{ run: AgentRun; transcript: Transcript; observedLive: boolean }>()
const emit = defineEmits<{ ready: [id: string]; disposed: [id: string] }>()
onMounted(() => emit('ready', props.run.id))
onBeforeUnmount(() => emit('disposed', props.run.id))
const developer = useDeveloper()
const panel = useAgentic(),
  agent = useAgent(),
  workbench = useWorkbench()
const clock = useNow()
const runScope = computed(() => homeScope.runs.has(props.run.id) ? 'home'
  : modelopsScope.runs.has(props.run.id) ? 'modelops' : undefined)
const runs = useRuns()
const modelops = useModelops()
const isModelopsTurn = computed(
  () => runs.modelopsSessionIds.includes(props.run.conversation_id) || !!agent.workshopTaskId,
)
const turnCvJobs = computed(() => {
  if (!isModelopsTurn.value) return []
  const ids = extractTurnJobIds(props.run, props.transcript.blocks, modelops.jobs)
  return ids
    .map((id) => modelops.jobs.find((job) => job.id === id))
    .filter((job): job is NonNullable<typeof job> => Boolean(job))
})
const turnStudyIds = computed(() => {
  const embedded = new Set<string>()
  for (const block of props.transcript.blocks) {
    if (block.kind !== 'surface') continue
    for (const match of block.content.program.matchAll(/EntityLink\(\s*"cv_image_study"\s*,\s*"([^"]+)"/g)) embedded.add(match[1])
  }
  return completedImageStudyIds(turnCvJobs.value).filter((id) => !embedded.has(id))
})
const coveredCvJobIds = computed(
  () =>
    new Set(
      turnCvJobs.value
        .filter((job) => {
          const op = String((job.params as Record<string, unknown>)?.op ?? '')
          return (
            op === 'train' ||
            op === 'evaluate' ||
            job.state === 'queued' ||
            job.state === 'running'
          )
        })
        .map((job) => job.id),
    ),
)
const watchedJobs = computed(() => {
  const jobs = isModelopsTurn.value
    ? modelops.jobs
    : runs.homeSessionIds.includes(props.run.conversation_id) && workbench.workspace.path
      ? runs.homeJobs : workbench.jobs
  return (props.run.watched_jobs ?? [])
    .filter((item) => !coveredCvJobIds.value.has(item.id))
    .map((item) => ({
      ...item, job: jobs.find((job) => job.id === item.id),
    }))
})
const hasInlineJobCard = computed(
  () => coveredCvJobIds.value.size > 0 || (props.run.status === 'waiting_job' && watchedJobs.value.length > 0),
)
const officeArtifacts = computed(() => runs.artifacts.filter((item) =>
  item.run_id === props.run.id && /\.(docx|xlsx|pdf)$/i.test(String(item.path_rel || item.name || '')),
))
const surfaceEmbeddedArtifactIds = computed(() => {
  const ids = new Set<string>()
  for (const block of props.transcript.blocks) {
    if (block.kind === 'surface' || block.kind === 'surface-draft') {
      for (const m of block.content.program.matchAll(/artifact:([A-Za-z0-9_-]{1,64})/g)) {
        ids.add(m[1])
      }
    }
  }
  return ids
})
const imageArtifacts = computed(() =>
  runs.artifacts.filter(
    (item) =>
      item.run_id === props.run.id &&
      (item.kind === 'image_preview' || item.kind === 'image') &&
      /\.(png|jpe?g|webp|gif)$/i.test(String(item.path_rel || item.name || '')) &&
      !surfaceEmbeddedArtifactIds.value.has(String(item.id)),
  ),
)

type StepGroup = { kind: 'steps'; id: string; blocks: Block[] }
type Segment = StepGroup | { kind: 'block'; block: Block }
const botTurn = computed(() => props.run.conversation_id === BOT_CONVERSATION_ID)
/** Consecutive reasoning/tool/sub-agent blocks form one step group on the run spine. */
const segments = computed<Segment[]>(() => {
  const result: Segment[] = []
  let botSteps: StepGroup | undefined
  for (const block of props.transcript.blocks) {
    if (block.kind === 'text' && !block.text) continue
    if (block.kind === 'surface-draft' && !['queued', 'running', 'waiting_job'].includes(props.run.status)) continue
    const step = block.kind === 'tool' || block.kind === 'reasoning' || block.kind === 'subagent' ||
      (block.kind === 'activity' && block.activityType !== 'yzpt.model_retry')
    const last = result.at(-1)
    if (step && botTurn.value) {
      if (!botSteps) {
        botSteps = { kind: 'steps', id: 'bot-progress', blocks: [] }
        result.push(botSteps)
      }
      botSteps.blocks.push(block)
    } else if (step && last?.kind === 'steps') last.blocks.push(block)
    else if (step) result.push({ kind: 'steps', id: block.id, blocks: [block] })
    else result.push({ kind: 'block', block })
  }
  return result.filter(
    (segment) => botTurn.value || !(hasInlineJobCard.value && segment.kind === 'steps' && isSoloAwaitJobsSegment(segment.blocks)),
  )
})
/** One progress card per staged repair, after the last file it changes. */
const repairTails = computed(() => {
  const last = new Map<string, string>()
  for (const block of props.transcript.blocks)
    if (block.kind === 'code-change' && block.content.repairId) last.set(block.content.repairId, block.id)
  return new Map([...last].map(([repairId, blockId]) => [blockId, repairId]))
})
function segmentKey(segment: Segment) {
  if (segment.kind === 'steps') return 'steps:' + segment.id
  const { block } = segment
  if (block.kind === 'surface' && block.viewKey) return block.viewKey
  if (block.kind === 'surface-draft') return block.id
  return block.kind + ':' + block.id
}
const runActive = computed(() => ['queued', 'running', 'waiting_job'].includes(props.run.status))
// AG-UI can replay a finished run through RUN_STARTED and RUN_FINISHED in separate reads.
// Keep the live presentation for runs observed in progress, even when a reply ends in one read.
const live = computed(
  () => props.observedLive &&
    (props.transcript.status === 'running' || (runActive.value && props.transcript.status === 'idle')),
)
const waitingForOutput = computed(
  () => live.value && !props.transcript.blocks.some(
    (block) => isActive(block) || (block.kind === 'text' && block.streaming && !!block.text),
  ),
)
const answer = computed(() =>
  props.transcript.blocks
    .filter((block): block is Extract<Block, { kind: 'text' }> => block.kind === 'text')
    .map((block) => block.text)
    .join('\n\n'),
)
const sources = computed(() => webSources(props.transcript.blocks))
const speech = useReadAloud()
const speaking = computed(() => speech.current.value === props.run.id)
const icons = computed(() => [...new Map(sources.value.map((source) => [source.origin, source])).values()].slice(0, 4))
function openSources(selected?: number) {
  panel.openPreview({ kind: 'web', runId: props.run.id, selected })
}
async function toggleSpeech() {
  if (speaking.value) return speech.stop(props.run.id)
  const text = spokenText(answer.value)
  if (!text) throw new Error(t('speechNoText'))
  await speech.speak(props.run.id, text)
}
function stopSpeech() {
  void speech.stop(props.run.id).catch(() => undefined)
}
watch(() => agent.deepseekTtsAvailable, (available) => { if (!available) stopSpeech() })
// View recycling must not cancel playback or discard a user's edits/expanded records.
const view = computed(() => agent.turnView(props.run.id))
const open = computed(() => view.value.open)
const expanded = (id: string, blocks: Block[]) =>
  open.value[id] ?? (!botTurn.value && live.value && blocks.some(isActive))
function isActive(block: Block) {
  return (
    live.value &&
    ((block.kind === 'tool' && (block.status === 'running' || block.status === 'streaming')) ||
      (block.kind === 'reasoning' && block.streaming) ||
      (block.kind === 'subagent' && block.status === 'running'))
  )
}
function summary(blocks: Block[]) {
  const tools = blocks.filter((block) => block.kind === 'tool') as Extract<Block, { kind: 'tool' }>[]
  const current = [...tools].reverse().find((block) => block.status !== 'done')
  if (current) return toolLabel(current.name, current.args)
  if (tools.length === 1) return toolLabel(tools[0].name, tools[0].args)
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
  if (block.kind === 'reasoning') return isActive(block) ? 'thinking_orbit' : 'thinking_orbit_done'
  if (block.kind === 'subagent') return 'branch_fork'
  return 'sparkle'
}
function headIcon(blocks: Block[]) {
  const current = activeBlock(blocks)
  if (botTurn.value && current) return 'thinking_orbit'
  if (current) return stepIcon(current)
  const awaiting = blocks.find((block) => block.kind === 'tool' && block.status === 'approval')
  if (awaiting) return stepIcon(awaiting)
  if (failedSteps(blocks)) return 'error_circle'
  const last = [...blocks].reverse().find((block) => block.kind !== 'activity')
  if (last?.kind === 'reasoning') return stepIcon(last)
  return blocks.length === 1 ? stepIcon(blocks[0]) : 'checkmark_circle'
}
/** The group title follows the step in progress; finished groups fall back to the summary. */
function headTitle(blocks: Block[]) {
  if (botTurn.value) {
    const thoughts = blocks.filter(block => block.kind === 'reasoning').length
    const tools = blocks.filter(block => block.kind === 'tool').length
    return [thoughts && format('botThoughtCount', thoughts), tools && format('botToolCount', tools)]
      .filter(Boolean).join(' · ') || t('botActivityLog')
  }
  const current = activeBlock(blocks)
  if (current?.kind === 'tool') return format('doingStep', toolLabel(current.name, current.args))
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
const parsedPrompt = computed(() => parseChannelPrompt(props.run.prompt))
const isWechatTurn = computed(() => parsedPrompt.value.channel === 'wechat')
const userText = computed(() => parsedPrompt.value.text)
/** Bot-internal delegation results arrive as model-facing prompts; render them as a result card. */
const delegationCallback = computed(() => parseDelegationCallback(props.run.prompt))
const awaitingApproval = computed(() => props.run.status === 'waiting_approval' &&
  !!props.run.pending_approvals?.length && agent.turns.at(-1)?.id === props.run.id)
const working = computed(() => live.value || runActive.value)
/** Wall-clock time of this task: ticking while it runs, fixed once it has finished. */
const duration = computed(() => {
  const start = parseTime(props.run.created_at)
  const end = props.run.finished_at ? parseTime(props.run.finished_at) : working.value ? clock.value : null
  return start === null || end === null ? '' : formatDuration(end - start).replace(/\.\d+/g, '')
})
const canEdit = computed(() => !!agent.config?.configured &&
  !working.value && !agent.active && !agent.streaming && !agent.submitting)
const canRegenerate = computed(() => canEdit.value && !!userText.value.trim() &&
  !props.run.answer_continuation && !action.value)
async function replay(text: string) {
  if (agent.turns.at(-1)?.id !== props.run.id) {
    const confirmed = await confirmAction(t('replaceTurnConfirm'), '', {
      confirmButtonText: t('regenerateAnswer'), cancelButtonText: t('cancel'),
    }).then(() => true, () => false)
    if (!confirmed) return
  }
  return workbench.perform(() => agent.submit(text, props.run))
}
const editing = computed({ get: () => view.value.editing, set: value => { view.value.editing = value } }),
  draft = computed({ get: () => view.value.draft, set: value => { view.value.draft = value } })
function startEdit() {
  draft.value = userText.value
  editing.value = true
}
async function resend() {
  const text = draft.value.trim()
  if (!text || !canEdit.value) return
  const sent = await replay(text)
  if (sent) editing.value = false
}
/** Surface clicks arrive as structured prompts; show them as the action the user took. */
const action = computed(() => {
  const value = parseActionPrompt(userText.value)
  if (!value) return null
  const values = Object.entries(value.values || {}).map(
    ([key, item]) => `${key}: ${Array.isArray(item) ? item.join(', ') : String(item)}`,
  )
  return { name: value.message, values }
})
</script>
<template>
  <article class="turn" :data-run="run.id">
    <DelegationCallbackCard v-if="delegationCallback && !run.answer_continuation" v-model:summary-open="open['delegation-summary']" :callback="delegationCallback" :time="run.created_at" />
    <div v-else-if="!run.answer_continuation && (userText || isWechatTurn || run.archived_attachments?.length)" class="user-block" :class="{ editing, 'from-wechat': isWechatTurn, 'has-attachments': run.attachments?.length, 'single-attachment': run.attachments?.length === 1 }">
    <div class="user-bubble agent-message user" :class="{ action: !!action, editing, 'from-wechat': isWechatTurn }">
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
      <template v-else>
        <div v-if="isWechatTurn" class="channel-source-pill wechat" data-testid="wechat-message-badge">
          <Icon name="wechat" :size="13" /><span>{{ t('wechatSource') }}</span>
        </div>
        <p v-if="userText" class="user-text">{{ userText }}</p>
      </template>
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
          :name="String(item.name)" :scope="runScope" readonly @open="panel.openPreview({ kind: 'attachment', id: String(item.id), scope: runScope })" />
      </ul>
      <ul v-if="run.archived_attachments?.length" class="archived-attachments" :aria-label="t('archivedAttachments')">
        <li v-for="(name, index) in run.archived_attachments" :key="index"><Icon name="attach" :size="13" />{{ name }}</li>
      </ul>
    </div>
    <UserMessageActions v-if="!editing" :time="run.archived_at || run.created_at" :text="userText" :editable="canRegenerate || (!action && !!userText)" :can-edit="canEdit" @edit="startEdit" />
    </div>
    <div class="agent-block agent-message assistant" :class="{ live }" :aria-busy="live">
      <template v-for="segment in segments" :key="segmentKey(segment)">
        <section
          v-if="segment.kind === 'steps'"
          :data-block="segment.id"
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
            <span v-if="!botTurn && headHint(segment.blocks)" class="spine-hint">{{ headHint(segment.blocks) }}</span>
            <Icon name="chevron_down" :size="13" class="spine-chevron" />
          </button>
          <div v-if="!botTurn || expanded(segment.id, segment.blocks)" class="spine-steps-wrap">
            <div class="spine-steps-inner">
              <ol class="spine-steps">
                <li v-for="block in segment.blocks" :key="block.kind + block.id" :data-block="block.id" :class="['step', block.kind, 'status' in block ? block.status : '', { active: isActive(block) }]">
                  <span class="step-icon"><Icon :name="stepIcon(block)" :size="13" /></span>
                  <div v-if="block.kind === 'tool'" class="tool-step" :class="{ 'has-inspector': !agent.workshopTaskId }">
                    <details class="tool-activity" :open="view.details[block.id] ?? botTurn" :data-tool="block.name" :data-block="block.id" @toggle="view.details[block.id] = ($event.target as HTMLDetailsElement).open" :class="{ failed: block.status === 'error', pending: block.status === 'running' || block.status === 'streaming' }">
                      <summary>
                        <span class="step-name">{{ toolLabel(block.name, block.args) }}</span>
                        <span class="step-hint">{{ toolPresentation(block).hint }}</span>
                        <Icon v-if="block.status === 'error'" name="error_circle" :size="14" />
                        <Icon name="chevron_down" :size="13" class="tool-chevron" />
                      </summary>
                      <div class="step-io">
                        <span>{{ t('taskInput') }}</span><pre>{{ toolPresentation(block).input }}</pre>
                        <template v-if="block.result"><span>{{ t('taskOutput') }}</span><pre>{{ toolPresentation(block).output }}</pre></template>
                      </div>
                    </details>
                    <button v-if="!agent.workshopTaskId" type="button" class="step-open" :aria-label="t('details')" :title="t('details')" @click="panel.openTask(run.id, block.id)"><Icon name="open" :size="13" /></button>
                  </div>
                  <details v-else-if="block.kind === 'reasoning'" class="reasoning" :data-block="block.id" :open="view.details[block.id] ?? (botTurn || isActive(block))" @toggle="view.details[block.id] = ($event.target as HTMLDetailsElement).open">
                    <summary><span class="step-name">{{ t('thinking') }}</span></summary>
                    <p>{{ block.text }}</p>
                  </details>
                  <button v-else-if="block.kind === 'subagent'" type="button" class="subagent-step" :data-block="block.id" @click="panel.show('subagents')">
                    <span class="step-name">{{ t('agentToolDelegate') }}</span><span class="step-hint">{{ block.name }}</span>
                  </button>
                  <span v-else-if="block.kind === 'activity'" class="step-name muted">{{ activityLabel(block.activityType) }}</span>
                </li>
              </ol>
            </div>
          </div>
        </section>
        <template v-else-if="segment.block.kind === 'code-change'">
          <CodeChange v-model:expanded="open['code:' + segment.block.id]" :data-block="segment.block.id" :change="segment.block.content" :conversation-id="run.conversation_id" />
          <RepairProgress v-if="repairTails.get(segment.block.id)" :repair-id="repairTails.get(segment.block.id)!" />
        </template>
        <AgentMarkdown v-else-if="segment.block.kind === 'text'"
          :data-block="segment.block.id"
          :text="segment.block.text" :copyable="false"
          :streaming="live && segment.block.streaming" :reveal-on-mount="observedLive"
          :sources="sources" @citation="openSources" :class="{ streaming: live && segment.block.streaming }" />
        <div v-else-if="segment.block.kind === 'activity' && segment.block.activityType === 'yzpt.model_retry'"
          class="thinking-pulse" role="status">
          <Icon name="arrow_clockwise" :size="15" />
          <span class="thinking-label">{{ format('activityModelRetry', `${segment.block.content.retry}/${segment.block.content.max_retries}`) }}</span>
        </div>
        <OpenUiSurface v-else-if="segment.block.kind === 'surface' || segment.block.kind === 'surface-draft'"
          :data-block="segment.block.id"
          :surface="segment.block.content" :draft="segment.block.kind === 'surface-draft'" />
      </template>
      <ApprovalCard v-if="awaitingApproval" :run="run" />
      <CvTurnMonitor v-if="turnCvJobs.length" :jobs="turnCvJobs" />
      <ImageStudyResultCard v-for="id in turnStudyIds" :key="id" :study-id="id" />
      <div v-if="run.status === 'waiting_job' && watchedJobs.length" class="watched-jobs" role="status">
        <div v-for="item in watchedJobs" :key="item.id" class="watched-job">
          <div class="watched-job-head">
            <span class="watched-dot" />
            <strong>{{ item.title }}</strong>
            <span class="spacer" />
            <span v-if="item.job" class="thinking-label">{{ item.job.message }}</span>
            <span v-if="item.job" class="watched-pct">
              {{ Math.round(Math.min(1, Math.max(0, item.job.progress)) * 100) }}%
            </span>
          </div>
          <div v-if="item.job" class="watched-track" :aria-label="item.title">
            <div
              class="watched-fill"
              :style="{ width: `${Math.max(2, Math.min(100, Math.round(item.job.progress * 100)))}%` }"
            />
          </div>
        </div>
      </div>
      <div v-else-if="waitingForOutput && run.status !== 'waiting_job'" class="thinking-pulse" role="status">
        <Icon name="thinking_orbit" :size="15" />
        <span class="thinking-label">{{ t('agentWorking') }}</span>
      </div>
      <p v-if="transcript.error || (statusTerminal && run.message)" class="turn-error" role="alert">
        <Icon name="error_circle" :size="14" />{{ transcript.error || run.message }}
      </p>
      <div v-if="imageArtifacts.length" class="image-deliverables">
        <figure
          v-for="item in imageArtifacts"
          :key="String(item.id)"
          class="image-deliverable-card"
          @click="panel.openPreview({ kind: 'artifact', id: String(item.id) })"
        >
          <AuthorizedImage
            :src="`/api/v1/agent/artifacts/${String(item.id)}/preview.png?max_side=1280`"
            :alt="String(item.name || item.path_rel || '')"
            :scope="runScope"
          />
          <figcaption>
            <span>{{ String(item.name || item.path_rel || '').split(/[\\/]/).pop() }}</span>
          </figcaption>
        </figure>
      </div>
      <div v-if="officeArtifacts.length" class="office-deliverables">
        <OfficeArtifact v-for="item in officeArtifacts" :key="String(item.id)" :artifact="item" />
      </div>
      <button v-if="sources.length" type="button" class="web-source-trigger" @click="openSources()"
        :title="t('webSources')">
        <span class="web-source-icons"><WebSiteIcon v-for="site in icons" :key="site.origin" :origin="site.origin" :icon-url="site.iconUrl" /></span>
        {{ format('webPageCount', sources.length) }}
      </button>
      <footer v-if="(!live && answer) || canRegenerate || duration || developer.enabled" class="turn-actions">
        <button v-if="!live && answer" type="button" class="agent-icon-button" :aria-label="t(copied ? 'copied' : 'copy')" :title="t(copied ? 'copied' : 'copy')" @click="copyAnswer">
          <Icon :name="copied ? 'checkmark' : 'copy'" :size="15" />
        </button>
        <button v-if="!working && answer && agent.deepseekTtsAvailable" type="button" class="agent-icon-button"
          :aria-label="t(speaking ? 'stopReadAloud' : 'readAloud')" :title="t(speaking ? 'stopReadAloud' : 'readAloud')"
          :aria-pressed="speaking" @click="workbench.perform(toggleSpeech)">
          <Icon :name="speaking ? 'stop' : 'speaker_2'" :size="15" />
        </button>
        <button v-if="canRegenerate" type="button" class="agent-icon-button"
          :aria-label="t('regenerateAnswer')" :title="t('regenerateAnswer')" @click="replay(userText)">
          <Icon name="arrow_clockwise" :size="15" />
        </button>
        <button v-if="!working && answer && agent.canContinueAnswer(run)" type="button" class="agent-icon-button"
          :disabled="agent.submitting" :aria-label="t('continueAnswer')" :title="t('continueAnswer')"
          @click="workbench.perform(() => agent.continueRun(true))">
          <Icon name="play" :size="15" />
        </button>
        <span v-if="statusTerminal && !live" class="status-tag" :class="run.status">{{ t(run.status as TextKey) }}</span>
        <span v-if="duration" class="turn-elapsed" :class="{ live: working }"><Icon name="history" :size="13" />{{ format('elapsedTime', duration) }}</span>
        <DevTurnMeta v-if="developer.enabled" :run="run" />
      </footer>
    </div>
  </article>
</template>

<style scoped>
.watched-jobs {
  display: grid;
  gap: 8px;
}
.watched-job {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid color-mix(in srgb, var(--yz-accent) 28%, var(--yz-border));
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
  font-size: 12.5px;
}
.watched-job-head {
  display: flex;
  align-items: center;
  gap: 7px;
}
.watched-job-head strong {
  font-weight: 600;
  color: var(--yz-text);
}
.watched-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: none;
  background: var(--yz-warning);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--yz-warning) 20%, transparent);
}
.watched-pct {
  color: var(--yz-muted);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}
.watched-track {
  height: 5px;
  border-radius: 999px;
  background: var(--yz-subtle);
  overflow: hidden;
}
.watched-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--yz-accent);
  transition: width 300ms var(--yz-ease);
}
.image-deliverables {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 340px));
  gap: 10px;
}
.image-deliverable-card {
  margin: 0;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  overflow: hidden;
  cursor: pointer;
  box-shadow: var(--yz-shadow-sm);
  transition: border-color 140ms var(--yz-ease), transform 140ms var(--yz-ease);
}
.image-deliverable-card:hover {
  border-color: var(--yz-accent);
  transform: translateY(-1px);
}
.image-deliverable-card :deep(img) {
  display: block;
  width: 100%;
  max-height: 280px;
  object-fit: contain;
  background: var(--yz-subtle);
}
.image-deliverable-card figcaption {
  padding: 6px 10px;
  font-size: 12px;
  color: var(--yz-muted);
  border-top: 1px solid var(--yz-border);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
