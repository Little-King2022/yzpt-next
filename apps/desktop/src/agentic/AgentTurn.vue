<script setup lang="ts">
import { computed, ref } from 'vue'
import type { AgentRun } from '../stores/agent'
import type { Block, Transcript } from './agui'
import { t, format, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AgentMarkdown from '../agent/components/AgentMarkdown.vue'
import A2uiSurface from './A2uiSurface.vue'
import { argumentHint, formatJson, toolLabel } from './toolNames'
import { useAgentic } from './workspace'

const props = defineProps<{ run: AgentRun; transcript: Transcript }>()
const panel = useAgentic()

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
  if (type.includes('enqueued')) return t('activityInput')
  if (type.includes('capability')) return t('activityCapability')
  if (type.includes('file')) return t('activityFile')
  return t('activityOther')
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
    <div class="user-bubble agent-message user" :class="{ action: userText.startsWith('[A2UI action]') }">
      <p v-if="action" class="user-text action-text">
        <Icon name="checkmark_circle" :size="15" /><span>{{ t('surfaceAction') }}</span><strong>{{ action.name }}</strong>
        <span v-for="item in action.values" :key="item" class="action-value">{{ item }}</span>
      </p>
      <p v-else class="user-text">{{ userText }}</p>
      <ul v-if="run.references?.length || run.attachments?.length" class="turn-context">
        <li v-for="item in run.references" :key="String(item.type) + item.id">
          <button type="button" class="context-token" @click="panel.openEntity(String(item.type), String(item.id))">
            <span>{{ t(refTypes[String(item.type)] || 'details') }}</span>{{ item.label }}
          </button>
        </li>
        <li v-for="item in run.attachments" :key="String(item.id)">
          <button type="button" class="context-token file" @click="panel.openPreview({ kind: 'attachment', id: String(item.id) })">
            <Icon name="document" :size="13" />{{ item.name }}
          </button>
        </li>
      </ul>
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
            <span class="spine-node" /><span class="spine-title">{{ summary(segment.blocks) }}</span>
            <Icon :name="expanded(segment.id, segment.blocks) ? 'chevron_up' : 'chevron_down'" :size="13" />
          </button>
          <ol v-show="expanded(segment.id, segment.blocks)" class="spine-steps">
            <li v-for="block in segment.blocks" :key="block.kind + block.id" :class="['step', block.kind, 'status' in block ? block.status : '']">
              <span class="spine-node" />
              <details v-if="block.kind === 'tool'" class="tool-activity" :data-tool="block.name" :class="{ failed: block.status === 'error', pending: block.status === 'running' || block.status === 'streaming' }">
                <summary>
                  <span class="step-name">{{ toolLabel(block.name) }}</span>
                  <span class="step-hint">{{ argumentHint(block.args) }}</span>
                  <span v-if="block.status === 'running' || block.status === 'streaming'" class="spinner small" />
                  <Icon v-else-if="block.status === 'error'" name="error_circle" :size="14" />
                  <button type="button" class="step-open" :aria-label="t('details')" :title="t('details')" @click.prevent="panel.openTask(run.id, block.id)"><Icon name="open" :size="13" /></button>
                </summary>
                <div class="step-io">
                  <span>{{ t('taskInput') }}</span><pre>{{ formatJson(block.args) }}</pre>
                  <template v-if="block.result"><span>{{ t('taskOutput') }}</span><pre>{{ formatJson(block.result).slice(0, 4000) }}</pre></template>
                </div>
              </details>
              <details v-else-if="block.kind === 'reasoning'" class="reasoning" :open="block.streaming">
                <summary><span class="step-name">{{ t('thinking') }}</span><span v-if="block.streaming" class="spinner small" /></summary>
                <p>{{ block.text }}</p>
              </details>
              <button v-else-if="block.kind === 'subagent'" type="button" class="subagent-step" @click="panel.show('subagents')">
                <span class="step-name">{{ t('agentToolDelegate') }}</span><span class="step-hint">{{ block.name }}</span>
                <span v-if="block.status === 'running'" class="spinner small" />
              </button>
              <span v-else-if="block.kind === 'activity'" class="step-name muted">{{ activityLabel(block.activityType) }}</span>
            </li>
          </ol>
        </section>
        <AgentMarkdown v-else-if="segment.block.kind === 'text'" :text="segment.block.text" :copyable="false" :class="{ streaming: segment.block.streaming }" />
        <A2uiSurface v-else-if="segment.block.kind === 'surface'" :surface="segment.block.content" />
      </template>
      <div v-if="live && !transcript.blocks.length" class="thinking-pulse" role="status"><span class="spine-node" />{{ t('agentWorking') }}</div>
      <p v-if="transcript.error || (statusTerminal && run.message)" class="turn-error" role="alert">
        <Icon name="error_circle" :size="14" />{{ transcript.error || run.message }}
      </p>
      <footer v-if="!live && answer" class="turn-actions">
        <button type="button" class="agent-icon-button" :aria-label="t(copied ? 'copied' : 'copy')" :title="t(copied ? 'copied' : 'copy')" @click="copyAnswer">
          <Icon :name="copied ? 'checkmark' : 'copy'" :size="15" />
        </button>
        <span v-if="statusTerminal" class="status-tag" :class="run.status">{{ t(run.status as TextKey) }}</span>
      </footer>
    </div>
  </article>
</template>
