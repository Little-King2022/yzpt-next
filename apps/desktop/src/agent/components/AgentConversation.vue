<script setup lang="ts">
import { computed, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useAgent } from '../../stores/agent'
import { useWorkbench } from '../../stores/workbench'
import { t, type TextKey } from '../../app/i18n'
import { submitsPrompt } from '../../workbench/mode'
import Icon from '../../app/Icon.vue'
import ToolActivity from './ToolActivity.vue'
import AgentPlan from './AgentPlan.vue'
import SubagentActivity from './SubagentActivity.vue'
import AgentArtifact from './AgentArtifact.vue'
import { useRuns } from '../../stores/runs'
import AgentMarkdown from './AgentMarkdown.vue'
import AgentProposal from './AgentProposal.vue'
import { useWorkbenchMode } from '../../stores/mode'
import type { components } from '../../api/schema'

const agent = useAgent(),
  workbench = useWorkbench()
const runState = useRuns()
const mode = useWorkbenchMode()
const proposals = computed(() =>
  runState.proposals.filter((item) =>
    agent.runs.some(
      (run) => run.id === item.run_id && run.conversation_id === agent.selected?.conversation_id,
    ),
  ),
)
const budgetOpen = ref(false)
const budget = ref<components['schemas']['AgentBudget']>({
  max_requests: 128,
  max_tool_calls: 512,
  max_tokens: 4000000,
  max_runtime_seconds: 1800,
})
function requestContinue() {
  if (agent.selected?.status === 'budget_exhausted') {
    const config = agent.config?.config
    if (config)
      budget.value = {
        max_requests: config.max_requests,
        max_tool_calls: config.max_tool_calls,
        max_tokens: config.max_tokens,
        max_runtime_seconds: config.max_runtime_seconds,
      }
    budgetOpen.value = true
  } else void workbench.perform(() => agent.continueRun())
}
async function continueWithBudget() {
  budgetOpen.value = false
  await workbench.perform(() => agent.continueRun(budget.value))
}
const activityLabel = computed(() => {
  if (compacting.value) return t('agentCompacting')
  if (agent.selected?.status === 'waiting_job') return t('agentComputing')
  const tools = agent.messages.flatMap((message) => message.parts)
  if (
    tools.some(
      (part) =>
        'state' in part && ['input-streaming', 'input-available'].includes(String(part.state)),
    )
  )
    return t('agentUsingTools')
  return t('agentWorking')
})
const compacting = computed(() => {
  const event = runState.events
    .filter(
      (item) =>
        item.run_id === agent.selectedId &&
        ['context.compacting', 'context.compacted'].includes(item.type),
    )
    .at(-1)
  return agent.active && event?.type === 'context.compacting'
})
const contextUsage = computed(() => agent.selected?.context_usage || {})
const contextPercent = computed(() => {
  const used = Number(contextUsage.value.used_tokens_estimate || 0)
  const window = Number(contextUsage.value.window_tokens || 0)
  return window ? Math.round((used / window) * 100) : 0
})
const inputObservation = computed(() =>
  agent.active || agent.canContinue
    ? workbench.observations.find((item) => item.id === agent.selected?.observation_id)
    : workbench.activeObservation,
)
const inputRevision = computed(() =>
  agent.active || agent.canContinue
    ? agent.selected?.context?.plot_revision
    : workbench.collection.revision,
)
const subruns = computed(() =>
  agent.runs.filter((run) => run.parent_run_id && run.root_run_id === agent.selected?.root_run_id),
)
const artifacts = computed(() => {
  const ids = new Set(
    agent.runs
      .filter((run) => run.conversation_id === agent.selected?.conversation_id)
      .map((run) => run.id),
  )
  return runState.artifacts.filter(
    (artifact) => typeof artifact.run_id === 'string' && ids.has(artifact.run_id),
  )
})
const supplementalInputs = computed(() =>
  runState.controls.filter(
    (control) =>
      control.action === 'input' &&
      control.run_id === agent.selectedId &&
      typeof control.payload?.prompt === 'string',
  ),
)
const prompt = ref(''),
  scroller = ref<HTMLElement>(),
  atBottom = ref(true),
  unread = ref(false)
const composing = ref(false)
let sizeObserver: ResizeObserver | undefined
onMounted(() => {
  sizeObserver = new ResizeObserver(() => {
    if (atBottom.value) void bottom()
  })
  const content = scroller.value?.firstElementChild
  if (content) sizeObserver.observe(content)
})
onBeforeUnmount(() => sizeObserver?.disconnect())
watch(
  () => agent.selectedId,
  () => {
    atBottom.value = true
    unread.value = false
  },
)
function scroll() {
  const host = scroller.value
  if (host) atBottom.value = host.scrollHeight - host.scrollTop - host.clientHeight < 56
  if (atBottom.value) unread.value = false
}
async function bottom() {
  await nextTick()
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight })
  atBottom.value = true
  unread.value = false
}
watch(
  () => agent.messages,
  () => {
    if (atBottom.value) void bottom()
    else unread.value = true
  },
)
async function send() {
  if (
    !prompt.value.trim() ||
    (agent.streaming && !agent.active) ||
    agent.submitting ||
    !agent.config?.configured
  )
    return
  const value = prompt.value
  prompt.value = ''
  atBottom.value = true
  const accepted = await workbench.perform(() => agent.submit(value))
  if (!accepted && !prompt.value) prompt.value = value
}
function keydown(event: KeyboardEvent) {
  if (!composing.value && submitsPrompt(event)) {
    event.preventDefault()
    void send()
  }
}
function rename(event: Event) {
  void workbench.perform(() => agent.rename((event.target as HTMLInputElement).value))
}
</script>
<template>
  <section class="conversation" :aria-label="t('conversation')">
    <header class="conversation-header">
      <span class="conversation-emblem"><Icon name="sparkle" :size="17" /></span>
      <strong v-if="!agent.selected">{{ t('newTask') }}</strong>
      <input
        v-if="agent.selected"
        class="session-title"
        :value="agent.title(agent.selected)"
        :aria-label="t('taskName')"
        @change="rename"
      />
      <span v-if="agent.selected" class="status-tag" :class="agent.selected.status">{{
        t(agent.selected.status as TextKey)
      }}</span>
      <span class="spacer" />
      <button
        v-if="agent.canContinue"
        class="button small"
        :disabled="agent.submitting"
        @click="requestContinue"
      >
        {{ t('continueRun') }}
      </button>
      <button
        v-if="agent.active"
        class="button small"
        :disabled="agent.pausing || agent.cancelling"
        @click="workbench.perform(agent.pause)"
      >
        {{ t(agent.pausing ? 'pausing' : 'pauseRun') }}
      </button>
      <button
        v-if="agent.selectedId && !agent.streaming"
        class="button small"
        @click="workbench.perform(agent.reconnect)"
      >
        <Icon name="arrow_sync" :size="16" /><span>{{ t('reconnect') }}</span>
      </button>
      <button
        v-if="agent.active"
        class="button small"
        :disabled="agent.cancelling"
        @click="workbench.perform(agent.cancel)"
      >
        {{ t(agent.cancelling ? 'cancelling' : 'cancelRun') }}
      </button>
      <button
        class="agent-icon-button"
        :title="t('evidence')"
        :aria-label="t('evidence')"
        :aria-pressed="mode.evidenceOpen"
        @click="mode.toggleEvidence()"
      >
        <Icon name="panel_right" :size="18" />
      </button>
      <button
        v-if="agent.selected?.observation_id"
        class="agent-icon-button"
        :aria-label="t('manualTakeover')"
        :title="t('manualTakeover')"
        @click="workbench.perform(() => agent.handoff('takeover'))"
      >
        <Icon name="hand_left" :size="17" />
      </button>
    </header>
    <div v-if="agent.selected" class="context-chips run-context">
      <span v-if="contextUsage.window_tokens" class="status-tag">
        {{ t('agentContextUsage') }} ≈ {{ contextPercent }}%
      </span>
      <span v-if="contextUsage.compactions" class="status-tag">
        {{ t('agentCompacted') }} · {{ contextUsage.compactions }}
      </span>
      <span v-if="agent.selected.observation_id" class="status-tag">{{
        workbench.observations.find((item) => item.id === agent.selected?.observation_id)?.name ||
        agent.selected.observation_id
      }}</span>
      <details>
        <summary>{{ t('runInput') }}</summary>
        <pre>{{ JSON.stringify(agent.selected.context, null, 2) }}</pre>
      </details>
    </div>
    <div ref="scroller" class="messages selectable-text" @scroll="scroll">
      <div class="conversation-column">
        <AgentPlan v-if="agent.selected?.plan" :plan="agent.selected.plan" />
        <div v-if="!agent.messages.length" class="agent-welcome">
          <div class="welcome-mark"><Icon name="leaf_two" :size="34" /></div>
          <span class="welcome-project">{{ workbench.workspace.project?.name }}</span>
          <h1>{{ t('agentWelcome') }}</h1>
          <div class="welcome-context" v-if="inputObservation">
            <Icon name="layer" :size="15" />{{ inputObservation.name }}
          </div>
        </div>
        <article
          v-for="message in agent.messages"
          :key="message.id"
          class="agent-message"
          :class="message.role"
        >
          <span class="message-role"
            ><Icon v-if="message.role !== 'user'" name="sparkle" :size="15" />{{
              t(message.role === 'user' ? 'userMessage' : 'agentAnswer')
            }}</span
          >
          <template v-for="(part, index) in message.parts" :key="index">
            <AgentMarkdown
              v-if="part.type === 'text' && message.role !== 'user'"
              :text="part.text"
            />
            <p v-else-if="part.type === 'text'" class="message-text user-text">{{ part.text }}</p>
            <ToolActivity
              v-else-if="part.type.startsWith('tool-') || part.type === 'dynamic-tool'"
              :part="part"
            />
          </template>
        </article>
        <div v-if="agent.streaming" class="generation-status" role="status">
          <span class="activity-orbit"><i /><i /><i /></span>{{ activityLabel }}
        </div>
        <p v-if="agent.streamError" class="error-message" role="alert">
          {{ agent.streamError.message }}
        </p>
        <p v-if="agent.selected?.message" class="error-message" role="status">
          {{ agent.selected.message }}
        </p>
        <SubagentActivity v-for="run in subruns" :key="run.id" :run="run" />
        <AgentProposal v-for="proposal in proposals" :key="proposal.id" :proposal="proposal" />
        <article
          v-for="input in supplementalInputs"
          :key="input.request_id"
          class="agent-message user supplemental-input"
        >
          <span class="message-role">{{ t('supplementalInput') }}</span
          ><span class="status-tag">{{
            t(
              input.status === 'pending'
                ? 'queued'
                : input.outcome === 'superseded'
                  ? 'cancelled'
                  : input.outcome === 'rejected'
                    ? 'failed'
                    : 'received',
            )
          }}</span>
          <p class="message-text">{{ input.payload?.prompt }}</p>
        </article>
        <section v-if="artifacts.length" class="agent-artifacts" :aria-label="t('artifacts')">
          <h3>{{ t('artifacts') }}</h3>
          <AgentArtifact
            v-for="artifact in artifacts"
            :key="String(artifact.id)"
            :artifact="artifact"
          />
        </section>
      </div>
    </div>
    <button v-if="unread" class="button new-messages" @click="bottom">
      {{ t('newMessages') }}
    </button>
    <form class="agent-prompt" @submit.prevent="send">
      <div class="composer-surface">
        <div class="context-chips">
          <span v-if="inputObservation" class="status-tag">{{ inputObservation.name }}</span
          ><span v-if="inputObservation" class="status-tag"
            >{{ t('savedRevision') }} {{ inputRevision }}</span
          ><span
            v-if="workbench.dirty && inputObservation?.id === workbench.observationId"
            class="status-tag"
            >{{ t('usesSavedPlots') }}</span
          >
          <span v-if="workbench.externalPlotRevision != null" class="status-tag"
            >{{ t('proposalSavedChanged') }} · {{ workbench.externalPlotRevision }}</span
          >
        </div>
        <textarea
          v-model="prompt"
          :aria-label="t('agentPrompt')"
          :placeholder="t('agentPromptExample')"
          :disabled="!agent.config?.configured"
          rows="2"
          @keydown="keydown"
          @compositionstart="composing = true"
          @compositionend="composing = false"
        />
        <div class="prompt-actions">
          <span v-if="!agent.config?.configured" class="muted">{{ t('modelNotConfigured') }}</span
          ><span v-else class="composer-model"
            ><Icon name="sparkle" :size="13" />{{ agent.config?.config.model_id }}</span
          ><span class="spacer" /><span class="composer-shortcut">↵</span
          ><button
            class="send-button"
            :aria-label="t(agent.active ? 'supplementalInput' : 'sendMessage')"
            :title="t(agent.active ? 'supplementalInput' : 'sendMessage')"
            :disabled="
              !prompt.trim() ||
              (agent.streaming && !agent.active) ||
              agent.submitting ||
              !agent.config?.configured
            "
            type="submit"
          >
            <Icon name="arrow_upload" :size="18" />
          </button>
        </div>
      </div>
    </form>
    <el-dialog
      v-model="budgetOpen"
      class="agent-dialog"
      :title="t('agentContinueBudget')"
      width="440px"
      append-to-body
      ><el-form label-position="top"
        ><el-form-item :label="t('agentRequestBudget')"
          ><el-input-number v-model="budget.max_requests" :min="1" :max="1000" /></el-form-item
        ><el-form-item :label="t('agentTokenBudget')"
          ><el-input-number
            v-model="budget.max_tokens"
            :min="1000"
            :max="100000000"
            :step="50000" /></el-form-item
        ><el-form-item :label="t('agentToolBudget')"
          ><el-input-number v-model="budget.max_tool_calls" :min="1" :max="4096" /></el-form-item
        ><el-form-item :label="t('agentTimeBudget')"
          ><el-input-number
            v-model="budget.max_runtime_seconds"
            :min="5"
            :max="86400"
            :step="60" /></el-form-item></el-form
      ><template #footer
        ><button class="button" @click="budgetOpen = false">{{ t('cancel') }}</button
        ><button class="button primary" @click="continueWithBudget">
          {{ t('continueRun') }}
        </button></template
      ></el-dialog
    >
  </section>
</template>
<style scoped>
.conversation {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  flex: 1;
  position: relative;
}
.conversation-header {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 14px 24px;
  min-height: 62px;
}
.conversation-header .button {
  background: transparent;
  border-color: transparent;
  padding: 5px 7px;
  gap: 4px;
  color: var(--yz-muted);
}
.conversation-header .button:hover {
  background: var(--yz-hover);
}
.conversation-emblem {
  display: flex;
  color: var(--yz-accent);
}
.session-title {
  min-width: 70px;
  width: 100%;
  flex: 1;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--yz-text);
  padding: 4px;
  font: inherit;
  font-weight: 600;
  text-overflow: ellipsis;
}
.session-title:focus {
  border-color: var(--yz-border-strong);
}
.messages {
  flex: 1;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  padding: 24px 30px;
}
.conversation-column {
  max-width: 760px;
  margin: 0 auto;
}
.agent-welcome {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 16px;
  min-height: 280px;
  padding: 38px 0;
  animation: agent-enter 400ms ease-out;
}
.welcome-mark {
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
  border: 1px solid color-mix(in srgb, var(--yz-accent) 15%, transparent);
  border-radius: 20px;
  width: 70px;
  height: 70px;
  display: grid;
  place-items: center;
  margin-bottom: 7px;
  box-shadow: 0 8px 24px color-mix(in srgb, var(--yz-accent) 7%, transparent);
}
.welcome-project {
  font-size: 12px;
  color: var(--yz-muted);
}
.agent-welcome h1 {
  font-size: clamp(23px, 2vw, 31px);
  letter-spacing: -0.05em;
  font-weight: 500;
}
.welcome-context {
  display: flex;
  gap: 6px;
  align-items: center;
  color: var(--yz-muted);
  font-size: 12px;
}
.agent-message {
  margin-bottom: 30px;
  animation: agent-enter 220ms ease-out;
}
.agent-message.user {
  background: var(--yz-subtle);
  border: 1px solid var(--yz-border);
  padding: 14px 18px;
  border-radius: 16px 16px 4px 16px;
  margin-left: 36px;
}
.message-role {
  color: var(--yz-muted);
  font-size: 11px;
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 10px;
}
.assistant > .message-role {
  color: var(--yz-accent);
  font-weight: 600;
}
.user > .message-role {
  display: none;
}
.user-text,
.supplemental-input .message-text {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.8;
  font-size: 14px;
  user-select: text;
}
.generation-status {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--yz-muted);
  font-size: 12px;
  margin: 18px 0;
}
.activity-orbit {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.activity-orbit i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--yz-accent);
  animation: agent-breathe 1.6s ease-in-out infinite;
}
.activity-orbit i:nth-child(2) {
  animation-delay: 0.2s;
}
.activity-orbit i:nth-child(3) {
  animation-delay: 0.4s;
}
.error-message {
  color: var(--yz-danger);
  background: var(--yz-danger-soft);
  border-radius: 10px;
  padding: 12px 15px;
  overflow-wrap: anywhere;
}
.context-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  font-size: 11px;
}
.run-context {
  padding: 0 28px 10px;
  color: var(--yz-muted);
}
.context-chips details {
  min-width: 0;
  max-width: 100%;
}
.context-chips summary {
  cursor: pointer;
}
.context-chips pre {
  overflow: auto;
  max-height: 180px;
  white-space: pre-wrap;
  font-family: var(--yz-mono);
}
.agent-prompt {
  flex: none;
  padding: 8px 30px 22px;
}
.composer-surface {
  max-width: 760px;
  margin: 0 auto;
  background: var(--yz-panel);
  border: 1px solid var(--yz-border-strong);
  border-radius: 18px;
  padding: 12px 14px 10px;
  box-shadow: 0 3px 16px color-mix(in srgb, var(--yz-text) 4%, transparent);
  transition:
    border-color 180ms,
    box-shadow 180ms;
}
.composer-surface:focus-within {
  border-color: color-mix(in srgb, var(--yz-accent) 50%, var(--yz-border));
  box-shadow: 0 3px 20px color-mix(in srgb, var(--yz-accent) 8%, transparent);
}
.agent-prompt .context-chips {
  padding-bottom: 8px;
}
textarea {
  width: 100%;
  resize: none;
  font: inherit;
  font-size: 14px;
  line-height: 1.65;
  color: var(--yz-text);
  background: transparent;
  border: 0;
  padding: 4px 2px;
  min-height: 60px;
  max-height: 200px;
  field-sizing: content;
  outline: none;
}
textarea::placeholder {
  color: var(--yz-faint);
}
.prompt-actions {
  display: flex;
  align-items: center;
  margin-top: 8px;
  gap: 8px;
}
.composer-model {
  color: var(--yz-muted);
  font-size: 11px;
  display: flex;
  align-items: center;
  gap: 5px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.composer-shortcut {
  color: var(--yz-faint);
  font-size: 15px;
}
.send-button {
  display: grid;
  place-items: center;
  flex: none;
  width: 32px;
  height: 32px;
  border: 0;
  border-radius: 10px;
  background: var(--yz-text);
  color: var(--yz-panel);
  cursor: pointer;
  transition:
    transform 160ms,
    opacity 160ms;
}
.send-button:hover:not(:disabled) {
  transform: translateY(-1px);
}
.send-button:disabled {
  opacity: 0.25;
  cursor: default;
}
.new-messages {
  position: absolute;
  bottom: 192px;
  left: 50%;
  transform: translateX(-50%);
  box-shadow: var(--yz-shadow);
  border-radius: 18px !important;
}
.agent-artifacts h3 {
  font-size: 12px;
  color: var(--yz-muted);
  margin: 20px 0 12px;
}
@media (max-width: 1450px) {
  .messages {
    padding: 20px 22px;
  }
  .agent-prompt {
    padding: 8px 22px 18px;
  }
  .conversation-header {
    padding: 12px 18px;
    gap: 6px;
  }
}
</style>
