<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useAgent } from '../stores/agent'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import type { components } from '../api/schema'
import Icon from '../app/Icon.vue'
import { useDialogLayer } from '../ui/layers'
import AgentTurn from './AgentTurn.vue'
import Composer from './Composer.vue'
import TaskRecommendations from './TaskRecommendations.vue'
import UserMessageActions from './UserMessageActions.vue'
import AgentProposal from '../agent/components/AgentProposal.vue'
import { useAgentic } from './workspace'
import { mt } from '../modelops/zh-CN'

const props = withDefaults(defineProps<{ workshop?: boolean; available?: boolean }>(), {
  available: true,
})
const agent = useAgent(),
  runState = useRuns(),
  workbench = useWorkbench(),
  panel = useAgentic()
const scroller = ref<HTMLElement>(),
  atBottom = ref(true),
  unread = ref(false)
const session = computed(() => props.available
  ? runState.sessionRecords.find((item) => item.id === agent.conversationId)
  : undefined)
const proposalsFor = (runId: string) => runState.proposals.filter((item) => item.run_id === runId)
const inputsFor = (runId: string) =>
  runState.controls.filter(
    (control) =>
      control.action === 'input' && control.run_id === runId && typeof control.payload?.prompt === 'string',
  )
const inputState = (input: components['schemas']['AgentControlView']): TextKey =>
  input.status === 'pending'
    ? 'queued'
    : input.outcome === 'superseded'
      ? 'cancelled'
      : input.outcome === 'rejected'
        ? 'failed'
        : 'received'
// Scroll follows new content unless the reader moved up; a pill offers the jump back.
const signature = computed(() =>
  agent.turns
    .map((run) => {
      const value = agent.transcripts.get(run.id)
      const last = value?.blocks.at(-1)
      return `${run.id}:${value?.blocks.length}:${last && 'text' in last ? last.text.length : ''}:${run.status}`
    })
    .join('|'),
)
function scroll() {
  const host = scroller.value
  if (host) atBottom.value = host.scrollHeight - host.scrollTop - host.clientHeight < 64
  if (atBottom.value) unread.value = false
}
async function bottom(smooth = false) {
  await nextTick()
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
  atBottom.value = true
  unread.value = false
}
watch(signature, () => (atBottom.value ? void bottom() : (unread.value = true)))
watch(
  () => agent.conversationId,
  () => {
    editing.value = false
    void bottom()
  },
)
let observer: ResizeObserver | undefined
onMounted(() => {
  observer = new ResizeObserver(() => atBottom.value && void bottom())
  const content = scroller.value?.firstElementChild
  if (content) observer.observe(content)
})
onBeforeUnmount(() => observer?.disconnect())

const editing = ref(false),
  draft = ref(''),
  titleInput = ref<HTMLInputElement>()
async function startRename() {
  draft.value = session.value?.title || ''
  editing.value = true
  await nextTick()
  titleInput.value?.focus()
  titleInput.value?.select()
}
function commitRename() {
  if (!editing.value) return
  editing.value = false
  if (draft.value.trim() && draft.value !== session.value?.title)
    void workbench.perform(() => agent.rename(draft.value))
}
const budgetOpen = ref(false)
const { layer: budgetLayer, canCloseOnEscape: canCloseBudgetOnEscape } = useDialogLayer(() => budgetOpen.value)
const budget = ref<components['schemas']['AgentBudget']>({
  max_requests: 128,
  max_tool_calls: 512,
  max_tokens: 4000000,
  max_runtime_seconds: 1800,
})
function requestContinue() {
  const config = agent.config?.config
  if (agent.selected?.status === 'budget_exhausted') {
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
const composer = ref<InstanceType<typeof Composer>>()
const projectName = computed(() => workbench.workspace.project?.name)
</script>
<template>
  <section class="conversation" :aria-label="t('conversation')">
    <header class="pane-header">
      <button v-if="panel.sidebarCollapsed" class="agent-icon-button" :aria-label="t('expandSidebar')" :title="t('expandSidebar')" @click="panel.sidebarCollapsed = false"><Icon name="panel_left" :size="17" /></button>
      <template v-if="session">
        <input v-if="editing" ref="titleInput" v-model="draft" class="title-input" :aria-label="t('taskName')" maxlength="120" @keydown.enter="commitRename" @keydown.escape="editing = false" @blur="commitRename" />
        <button v-else class="title-button" :title="t('rename')" @dblclick="startRename" @click="startRename">{{ session.title }}</button>
        <span v-if="agent.selected" class="status-tag" :class="agent.selected.status">{{ t(agent.selected.status as TextKey) }}</span>
      </template>
      <strong v-else class="pane-title">{{ workshop ? mt('cvAgent') : t('newConversation') }}</strong>
      <span class="spacer" />
      <template v-if="available">
        <button v-if="agent.canContinue" class="header-action" :disabled="agent.submitting" @click="requestContinue">{{ t('continueRun') }}</button>
        <button v-if="agent.active" class="header-action" :disabled="agent.pausing || agent.cancelling" @click="workbench.perform(agent.pause)">{{ t(agent.pausing ? 'pausing' : 'pauseRun') }}</button>
        <button v-if="!workshop && agent.selected?.observation_id" class="agent-icon-button" :aria-label="t('manualTakeover')" :title="t('manualTakeover')" @click="workbench.perform(() => agent.handoff('takeover'))"><Icon name="hand_left" :size="17" /></button>
        <button v-if="agent.turns.length" class="agent-icon-button" :aria-label="t('reconnect')" :title="t('reconnect')" @click="workbench.perform(agent.reconnect)"><Icon name="arrow_sync" :size="16" /></button>
      </template>
      <slot name="panel-toggle">
        <button class="agent-icon-button" :aria-label="t(panel.panelOpen ? 'closePanel' : 'openPanel')" :title="t(panel.panelOpen ? 'closePanel' : 'openPanel')" :aria-pressed="panel.panelOpen" @click="panel.togglePanel()"><Icon name="panel_right" :size="17" /></button>
      </slot>
    </header>
    <div ref="scroller" class="messages selectable-text" @scroll="scroll">
      <div v-show="available" class="conversation-column">
        <div v-if="!agent.turns.length" class="agentic-empty">
          <div class="empty-emblem"><Icon :name="workshop ? 'brain_circuit' : 'leaf_two'" :size="30" /></div>
          <h1>{{ workshop ? mt('cvAgent') : t('agenticEmptyTitle') }}</h1>
          <span v-if="!workshop && projectName" class="muted">{{ projectName }}</span>
          <div v-if="workshop" class="cv-starters">
            <button type="button" class="button small" @click="composer?.sendRecommendation('检查当前任务就绪度，并主动执行下一项安全步骤')">{{ mt('inspectReadiness') }}</button>
            <button type="button" class="button small" @click="composer?.sendRecommendation('先检查本地模型库，再查找适合当前任务的 Hugging Face 候选')">{{ mt('searchCandidates') }}</button>
            <button type="button" class="button small primary" @click="composer?.sendRecommendation('根据当前任务事实继续推进下一步；只有缺少必要选择时再问我')">{{ mt('continueNext') }}</button>
          </div>
        </div>
        <template v-for="run in available ? agent.turns : []" :key="run.id">
          <AgentTurn :run="run" :transcript="agent.transcript(run.id)" />
          <article v-for="input in inputsFor(run.id)" :key="input.request_id" class="turn">
            <div class="user-block">
              <div class="user-bubble agent-message user supplemental-input">
                <span class="status-tag">{{ t(inputState(input)) }}</span>
                <p class="user-text message-text">{{ input.payload?.prompt }}</p>
              </div>
              <UserMessageActions :time="input.received_at" :text="String(input.payload?.prompt || '')" />
            </div>
          </article>
          <AgentProposal v-for="proposal in proposalsFor(run.id)" :key="proposal.id" :proposal="proposal" />
        </template>
        <TaskRecommendations v-if="!workshop" :disabled="!composer?.recommendationReady"
          @send="composer?.sendRecommendation($event)" @edit="composer?.editRecommendation($event)" />
        <p v-if="agent.streamError" class="turn-error" role="alert"><Icon name="error_circle" :size="14" />{{ agent.streamError.message }}</p>
      </div>
    </div>
    <Transition name="jump-pill">
      <button v-if="available && unread" class="jump-latest" @click="bottom(true)"><Icon name="chevron_down" :size="14" />{{ t('newMessages') }}</button>
    </Transition>
    <Composer v-if="available" ref="composer" />
    <el-dialog
      v-model="budgetOpen"
      :z-index="budgetLayer"
      :close-on-press-escape="canCloseBudgetOnEscape"
      class="agent-dialog"
      :title="t('agentContinueBudget')"
      width="440px"
      append-to-body
    >
      <el-form label-position="top">
        <el-form-item :label="t('agentRequestBudget')"><el-input-number v-model="budget.max_requests" :min="1" :max="1000" /></el-form-item>
        <el-form-item :label="t('agentTokenBudget')"><el-input-number v-model="budget.max_tokens" :min="1000" :max="100000000" :step="50000" /></el-form-item>
        <el-form-item :label="t('agentToolBudget')"><el-input-number v-model="budget.max_tool_calls" :min="1" :max="4096" /></el-form-item>
        <el-form-item :label="t('agentTimeBudget')"><el-input-number v-model="budget.max_runtime_seconds" :min="5" :max="86400" :step="60" /></el-form-item>
      </el-form>
      <template #footer>
        <button class="button" @click="budgetOpen = false">{{ t('cancel') }}</button>
        <button class="button primary" @click="continueWithBudget">{{ t('continueRun') }}</button>
      </template>
    </el-dialog>
  </section>
</template>
