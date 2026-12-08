<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useAgent } from '../stores/agent'
import { useBot } from '../stores/bot'
import { useSettingsDialog } from '../stores/settings'
import { useModelops } from '../stores/modelops'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import type { components } from '../api/schema'
import Icon from '../app/Icon.vue'
import Composer from './Composer.vue'
import BotSprite from '../bot/BotSprite.vue'
import { useBotActivity } from '../bot/activity'
import TaskRecommendations from './TaskRecommendations.vue'
import UserMessageActions from './UserMessageActions.vue'
import AgentProposal from '../agent/components/AgentProposal.vue'
import { parseChannelPrompt } from './channelPrompt'
import { followsAfterScroll } from './conversationScroll'
import { useAgentic } from './workspace'
import { mt, type ModelopsKey } from '../modelops/zh-CN'
import VirtualHistory from './VirtualHistory.vue'
import HistorySearch from './HistorySearch.vue'
import { useReadAloud } from './readAloud'

const AgentTurn = defineAsyncComponent(() => import('./AgentTurn.vue'))
const props = withDefaults(defineProps<{ workshop?: boolean; available?: boolean }>(), {
  available: true,
})
const agent = useAgent(),
  bot = useBot(),
  settings = useSettingsDialog(),
  modelops = useModelops(),
  runState = useRuns(),
  workbench = useWorkbench(),
  panel = useAgentic()
const scroller = ref<HTMLElement>(),
  composerDock = ref<HTMLElement>(),
  composerDockHeight = ref(136),
  atBottom = ref(true),
  unread = ref(false)
const history = ref<InstanceType<typeof VirtualHistory>>()
let historyIntent = false
let resumeFollowing = false
let copyAll = false
let fullSelection: { anchor: Node | null; focus: Node | null; start: number; end: number } | undefined
let locationRequest = 0
const speech = useReadAloud()
const observedLive = shallowRef(new Set<string>())
// The turn view loads on demand. Record live runs before that chunk can finish loading.
watch(
  () => [
    agent.submittedRunId,
    props.available ? agent.turns.map(({ id, status }) => ({ id, status })) : [],
  ] as const,
  ([submitted, turns]) => {
    const previous = observedLive.value
    observedLive.value = new Set(
      turns
        .filter(({ id, status }) =>
          id === submitted || previous.has(id) || ['queued', 'running', 'waiting_job'].includes(status),
        )
        .map(({ id }) => id),
    )
  },
  { immediate: true, flush: 'sync' },
)
const session = computed(() => props.available
  ? runState.sessionRecords.find((item) => item.id === agent.conversationId)
  : undefined)
function groupByRun<T extends { run_id: string }>(items: T[]) {
  const grouped = new Map<string, T[]>()
  for (const item of items) {
    const group = grouped.get(item.run_id)
    if (group) group.push(item)
    else grouped.set(item.run_id, [item])
  }
  return grouped
}
const proposalsByRun = computed(() => groupByRun(runState.proposals))
const inputsByRun = computed(() => groupByRun(
  runState.controls.filter((control) => control.action === 'input' && typeof control.payload?.prompt === 'string'),
))
const proposalsFor = (runId: string) => proposalsByRun.value.get(runId) ?? []
const inputsFor = (runId: string) => inputsByRun.value.get(runId) ?? []
const inputState = (input: components['schemas']['AgentControlView']): TextKey =>
  input.status === 'pending'
    ? 'queued'
    : input.outcome === 'superseded'
      ? 'cancelled'
      : input.outcome === 'rejected'
        ? 'failed'
        : 'received'
// Scroll follows new content unless the reader moved up; a pill offers the jump back.
let scrollFrame = 0
let previousScrollTop = 0
function scheduleBottom() {
  if (scrollFrame) return
  scrollFrame = requestAnimationFrame(() => {
    scrollFrame = 0
    if (atBottom.value) void bottom()
  })
}
function scroll() {
  const host = scroller.value
  if (host) {
    if (atBottom.value || resumeFollowing)
      atBottom.value = followsAfterScroll(atBottom.value, previousScrollTop, host.scrollTop,
        host.scrollHeight - host.scrollTop - host.clientHeight)
    previousScrollTop = host.scrollTop
    if (historyIntent && !atBottom.value && host.scrollTop < 280) loadOlder()
  }
  if (atBottom.value) unread.value = false
}
function scrollIntent(event: WheelEvent | KeyboardEvent) {
  if ((event.target as Element).closest('input, textarea, [contenteditable="true"]')) return
  if ('deltaY' in event || ['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) historyIntent = true
  if ('key' in event && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') {
    event.preventDefault()
    if (scroller.value) {
      const range = document.createRange()
      range.selectNodeContents(scroller.value)
      window.getSelection()?.removeAllRanges()
      window.getSelection()?.addRange(range)
      copyAll = true
      const selection = window.getSelection()!
      fullSelection = { anchor: selection.anchorNode, focus: selection.focusNode, start: selection.anchorOffset, end: selection.focusOffset }
    }
    return
  }
  if ('key' in event && !['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) return
  const upward = 'deltaY' in event
    ? event.deltaY < 0
    : ['ArrowUp', 'PageUp', 'Home'].includes(event.key) || (event.key === ' ' && event.shiftKey)
  resumeFollowing = !upward
  if (upward && !(event.target as Element).closest('input, textarea, [contenteditable="true"]')) {
    // Prepending during this wheel must not turn a previously clamped gesture into a scroll.
    if ('deltaY' in event && scroller.value && scroller.value.scrollTop <= 0) event.preventDefault()
    atBottom.value = false
    if (scroller.value && scroller.value.scrollTop < 280) loadOlder()
    else history.value?.hold()
  }
}
function loadOlder() {
  history.value?.hold()
  historyIntent = true
  resumeFollowing = false
  atBottom.value = false
  agent.loadOlderHistory()
}
async function bottom(smooth = false) {
  void smooth
  historyIntent = false
  resumeFollowing = false
  atBottom.value = true
  await nextTick()
  await history.value?.bottom()
  previousScrollTop = scroller.value?.scrollTop ?? 0
  atBottom.value = true
  unread.value = false
}
function requestVisible(ids: string[]) { if (historyIntent) agent.requestHistory(ids) }
function copy(event: ClipboardEvent) {
  if (!copyAll) { agent.cancelHistoryCopy(); return }
  event.preventDefault()
  void workbench.perform(agent.copyConversation)
}
function selectionChanged() {
  if (!copyAll || !fullSelection) return
  const selection = window.getSelection()
  if (!selection || selection.anchorNode !== fullSelection.anchor || selection.focusNode !== fullSelection.focus ||
    selection.anchorOffset !== fullSelection.start || selection.focusOffset !== fullSelection.end) {
    copyAll = false
    agent.cancelHistoryCopy()
  }
}
async function locateHistory(match: components['schemas']['AgentHistoryMatch']) {
  const request = ++locationRequest
  const scope = agent.historyScopeKey
  if (!agent.revealHistory(match.run_id)) return
  atBottom.value = false
  historyIntent = false
  resumeFollowing = false
  await nextTick()
  await history.value?.locate(match.run_id)
  if (!agent.historyReady(match.run_id)) await new Promise<void>(resolve => {
    const done = () => { stop(); clearTimeout(timer); resolve() }
    const stop = watch(() => [agent.historyReady(match.run_id), agent.historyScopeKey],
      ([ready, key]) => { if (ready || key !== scope) done() })
    const timer = setTimeout(done, 30000)
  })
  if (request !== locationRequest || scope !== agent.historyScopeKey) return
  if (['tool', 'reasoning', 'activity', 'subagent'].includes(match.kind)) {
    const view = agent.turnView(match.run_id)
    view.open['bot-progress'] = true
    for (const block of agent.transcript(match.run_id).blocks) view.open[block.id] = true
    view.details[match.block_id] = true
  }
  if (match.kind === 'code-change') agent.turnView(match.run_id).open['code:' + match.block_id] = true
  await nextTick()
  await history.value?.locate(match.run_id)
  await new Promise(requestAnimationFrame)
  const row = scroller.value?.querySelector(`[data-run="${CSS.escape(match.run_id)}"]`)
  const target = match.kind === 'input' ? scroller.value?.querySelector(`[data-virtual-run="${CSS.escape(match.run_id)}"] [data-input="${CSS.escape(match.block_id)}"]`)
    : match.kind === 'error' ? row?.querySelector('.turn-error')
    : match.block_id ? row?.querySelector(`[data-block="${CSS.escape(match.block_id)}"]`) : row
  if (target && scroller.value) {
    history.value?.align(target, 24)
    target.classList.add('history-search-focus')
    setTimeout(() => target.classList.remove('history-search-focus'), 2400)
  }
}
watch([() => agent.transcriptRevision, () => agent.visibleTurns],
  () => (atBottom.value ? scheduleBottom() : (unread.value = true)))
watch(
  () => agent.historyScopeKey,
  () => {
    locationRequest++
    copyAll = false
    historyIntent = false
    if (speech.current.value) void speech.stop(speech.current.value).catch(() => undefined)
    editing.value = false
    void bottom()
  },
)
let observer: ResizeObserver | undefined
onMounted(() => {
  document.addEventListener('copy', agent.cancelHistoryCopy, true)
  document.addEventListener('selectionchange', selectionChanged)
  observer = new ResizeObserver(() => atBottom.value && scheduleBottom())
  const content = scroller.value?.firstElementChild
  if (content) observer.observe(content)
})
onBeforeUnmount(() => {
  document.removeEventListener('copy', agent.cancelHistoryCopy, true)
  document.removeEventListener('selectionchange', selectionChanged)
  locationRequest++
  if (speech.current.value) void speech.stop(speech.current.value).catch(() => undefined)
  observer?.disconnect()
  cancelAnimationFrame(scrollFrame)
})
watch(
  composerDock,
  (node, _, onCleanup) => {
    if (!node) return
    const syncHeight = () => {
      const next = Math.ceil(node.getBoundingClientRect().height)
      if (!next || next === composerDockHeight.value) return
      const keepBottom = atBottom.value
      composerDockHeight.value = next
      if (keepBottom) scheduleBottom()
    }
    syncHeight()
    const dockObserver = new ResizeObserver(syncHeight)
    dockObserver.observe(node)
    onCleanup(() => dockObserver.disconnect())
  },
  { flush: 'post' },
)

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
function requestContinue() {
  void workbench.perform(() => agent.continueRun())
}
const composer = ref<InstanceType<typeof Composer>>()
const hasComposerDraft = computed(() => !!panel.composerDrafts.get(JSON.stringify([
  agent.historyScopeKey, agent.conversationId ? '' : agent.workshopTaskId,
]))?.trim())
const draftingEmpty = computed(() => !props.workshop && !agent.turns.length && hasComposerDraft.value)
const recommendationsExpanded = ref(false)
watch([() => agent.historyScopeKey, hasComposerDraft], () => { recommendationsExpanded.value = false })
const pet = useBotActivity()
const projectName = computed(() => workbench.workspace.project?.name)
const activeDelegation = computed(() =>
  !agent.isBotConversation && agent.conversationId
    ? bot.delegations.find((item) => item.conversation_id === agent.conversationId)
    : undefined,
)
watch(
  () => modelops.pendingAgentPrompt,
  (pending) => {
    if (!props.workshop || !props.available || !pending) return
    const text = pending.text
    const send = pending.send
    modelops.pendingAgentPrompt = null
    void nextTick(() => {
      if (send) composer.value?.sendRecommendation(text)
      else composer.value?.editRecommendation(text)
    })
  },
  { immediate: true },
)
const cvStarters = computed(() => {
  const detail = modelops.detail
  const priority = [
    'import_dataset',
    'review_annotations',
    'create_snapshot',
    'create_split',
    'install_runtime',
    'start_training',
    'resume_training',
    'evaluate_candidate',
    'register_candidate',
  ]
  const actions = detail?.readiness.actions ?? []
  const primaryAction =
    priority
      .map((code) => actions.find((item) => item.code === code))
      .find((item) => item && (item.available || item.code === 'install_runtime')) ??
    actions.find((item) => item.available)
  const first = !detail?.datasets.length
    ? {
        label: mt('importDataset'),
        prompt: '请引导我导入或从育种项目派生本任务的数据集，并检查数据格式与分组。',
      }
    : primaryAction?.code === 'review_annotations'
      ? {
          label: mt('annotations'),
          prompt: '请检查当前数据集的标注问题、待审核对象，并给出审核或 SAM 3 预标注建议。',
        }
      : primaryAction?.code === 'create_snapshot' || primaryAction?.code === 'create_split'
        ? {
            label: mt('prepareSplit'),
            prompt: '请检查当前数据集分组情况，帮助完成快照冻结和独立测试集划分。',
          }
        : primaryAction?.code === 'install_runtime'
          ? {
              label: mt('installRuntime'),
              prompt: '请协助确认并安装模型工坊训练运行时。',
            }
          : primaryAction?.code === 'start_training' || primaryAction?.code === 'resume_training'
            ? {
                label: mt('startTraining'),
                prompt: '请根据当前数据集规模与显卡条件推荐训练配方，并启动模型训练。',
              }
            : primaryAction?.code === 'evaluate_candidate'
              ? {
                  label: mt('evaluate'),
                  prompt: '请对尚未评估的候选模型发起独立测试集评估与 ONNX 对拍。',
                }
              : primaryAction?.code === 'register_candidate'
                ? {
                    label: mt('registerModel'),
                    prompt: '请核对已通过评估的候选模型参数，并协助注册到模型库。',
                  }
                : {
                    label: mt('inspectReadiness'),
                    prompt: '检查当前任务就绪度，并主动执行下一项安全步骤',
                  }
  const second =
    detail?.datasets.length && !detail.applicability_checks.length
      ? {
          label: mt('checkApplicability'),
          prompt: '使用当前任务的数据检查本地模型库适用性与 DINOv3 域距离。',
        }
      : {
          label: mt('searchCandidates'),
          prompt: '先检查本地模型库，再查找适合当前任务的 Hugging Face 候选',
        }
  return [
    { ...first, primary: false },
    { ...second, primary: false },
    {
      label: mt('continueNext'),
      prompt: '根据当前任务事实继续推进下一步；只有缺少必要选择时再问我',
      primary: true,
    },
  ]
})
</script>
<template>
  <section
    class="conversation"
    :class="{ 'has-composer': available, 'drafting-empty': draftingEmpty }"
    :style="{ '--composer-dock-height': `${composerDockHeight}px` }"
    :aria-label="t('conversation')"
  >
    <header class="pane-header">
      <button v-if="panel.sidebarCollapsed" class="agent-icon-button" :aria-label="t('expandSidebar')" :title="t('expandSidebar')" @click="panel.sidebarCollapsed = false"><Icon name="panel_left" :size="17" /></button>
      <button
        v-if="activeDelegation"
        type="button"
        class="wechat-chip back-bot-chip"
        data-testid="back-to-bot"
        @click="workbench.perform(bot.showConversation)"
      >
        <Icon name="arrow_left" :size="13" />{{ bot.botTitle }}
      </button>
      <template v-if="!workshop && agent.isBotConversation">
        <strong class="pane-title bot-pane-title"><Icon name="sparkle" :size="16" />{{ bot.botTitle }}</strong>
        <span v-if="agent.selected" class="status-tag" :class="agent.selected.status">{{ t(agent.selected.status as TextKey) }}</span>
      </template>
      <template v-else-if="session">
        <input v-if="editing" ref="titleInput" v-model="draft" class="title-input" :aria-label="t('taskName')" maxlength="120" @keydown.enter="commitRename" @keydown.escape="editing = false" @blur="commitRename" />
        <button v-else class="title-button" :title="t('rename')" @dblclick="startRename" @click="startRename">{{ session.title }}</button>
        <span v-if="agent.selected" class="status-tag" :class="agent.selected.status">{{ t(agent.selected.status as TextKey) }}</span>
      </template>
      <strong v-else class="pane-title">{{ workshop ? mt('cvAgent') : t('newConversation') }}</strong>
      <span class="spacer" />
      <template v-if="!workshop && agent.isBotConversation">
        <button
          type="button"
          class="wechat-chip"
          :class="{ online: bot.wechatOnline }"
          data-testid="bot-wechat-chip"
          @click="settings.show('channels')"
        >
          <Icon name="wechat" :size="14" class="wechat-chip-icon" />{{ t('wechatChannel') }} · {{ t(bot.wechatOnline ? 'wechatOnline' : 'wechatOffline') }}
        </button>
        <button
          type="button"
          class="agent-icon-button"
          :aria-label="t('botSoul')"
          :title="t('botSoul')"
          data-testid="bot-settings-open"
          @click="settings.show('bot')"
        >
          <Icon name="settings" :size="16" />
        </button>
      </template>
      <template v-if="available">
        <HistorySearch v-if="agent.turns.length" @locate="locateHistory" />
        <button v-if="agent.turns.length" class="agent-icon-button" :aria-label="t('copyConversation')" :title="t('copyConversation')" @click="workbench.perform(agent.copyConversation)"><Icon name="copy" :size="16" /></button>
        <button v-if="agent.canContinue" class="header-action" :disabled="agent.submitting" @click="requestContinue">{{ t('continueRun') }}</button>
        <button v-if="agent.active" class="header-action" :disabled="agent.pausing || agent.cancelling" @click="workbench.perform(agent.pause)">{{ t(agent.pausing ? 'pausing' : 'pauseRun') }}</button>
        <button v-if="!workshop && agent.selected?.observation_id" class="agent-icon-button" :aria-label="t('manualTakeover')" :title="t('manualTakeover')" @click="workbench.perform(() => agent.handoff('takeover'))"><Icon name="hand_left" :size="17" /></button>
        <button v-if="agent.turns.length" class="agent-icon-button" :aria-label="t('reconnect')" :title="t('reconnect')" @click="workbench.perform(agent.reconnect)"><Icon name="arrow_sync" :size="16" /></button>
      </template>
      <slot name="panel-toggle">
        <button class="agent-icon-button" :aria-label="t(panel.panelOpen ? 'closePanel' : 'openPanel')" :title="t(panel.panelOpen ? 'closePanel' : 'openPanel')" :aria-pressed="panel.panelOpen" @click="panel.togglePanel()"><Icon name="panel_right" :size="17" /></button>
      </slot>
    </header>
    <div ref="scroller" class="messages selectable-text" tabindex="0" @scroll="scroll" @wheel="scrollIntent" @keydown="scrollIntent" @copy="copy" @pointerdown="copyAll = false; agent.cancelHistoryCopy()" @click.capture="agent.cancelHistoryCopy()">
      <div v-show="available" class="conversation-column">
        <div v-if="!agent.turns.length && !draftingEmpty" class="agentic-empty">
          <BotSprite v-if="!workshop && workbench.appearance.showPet" class="welcome-pet" :motion="pet.motion"
            :aria-label="bot.botTitle" :title="bot.botTitle" @click="composer?.focus()" />
          <div v-else-if="workshop" class="empty-emblem"><Icon name="brain_circuit" :size="30" /></div>
          <h1>{{ workshop ? mt('cvAgent') : agent.isBotConversation ? bot.botTitle : t('agenticEmptyTitle') }}</h1>
          <span v-if="workshop && modelops.selectedTask" class="status-tag">
            {{ modelops.selectedTask.name }} · {{ mt(modelops.selectedTask.task_type as ModelopsKey) }}
          </span>
          <span v-else-if="!workshop && !agent.isBotConversation && projectName" class="muted">{{ projectName }}</span>
          <div v-if="workshop" class="cv-starters">
            <button
              v-for="item in cvStarters"
              :key="item.label"
              type="button"
              class="button starter-btn"
              :class="{ primary: item.primary }"
              @click="composer?.sendRecommendation(item.prompt)"
            >
              {{ item.label }}
            </button>
          </div>
        </div>
        <button v-if="agent.hasOlderHistory" class="history-older" @click="loadOlder">{{ t('loadOlderHistory') }}</button>
        <VirtualHistory :key="agent.historyScopeKey" ref="history" :runs="available ? agent.visibleTurns : []" :host="scroller" :scope-key="agent.historyScopeKey" :following="atBottom" @range="requestVisible">
          <template #default="{ run }">
          <AgentTurn
            v-if="agent.historyReady(run.id)"
            :run="run"
            :transcript="agent.transcript(run.id)"
            :observed-live="observedLive.has(run.id)"
          />
          <div v-else class="history-placeholder" :data-history-pending="run.id"><span class="spinner small" /></div>
          <article v-for="input in inputsFor(run.id)" :key="input.request_id" :data-input="input.request_id" class="turn">
            <div class="user-block" :class="{ 'from-wechat': parseChannelPrompt(String(input.payload?.prompt || '')).channel === 'wechat' }">
              <div class="user-bubble agent-message user supplemental-input" :class="{ 'from-wechat': parseChannelPrompt(String(input.payload?.prompt || '')).channel === 'wechat' }">
                <span class="status-tag">{{ t(inputState(input)) }}</span>
                <div v-if="parseChannelPrompt(String(input.payload?.prompt || '')).channel === 'wechat'" class="channel-source-pill wechat">
                  <Icon name="wechat" :size="13" /><span>{{ t('wechatSource') }}</span>
                </div>
                <p class="user-text message-text">{{ parseChannelPrompt(String(input.payload?.prompt || '')).text }}</p>
              </div>
              <UserMessageActions :time="input.received_at" :text="parseChannelPrompt(String(input.payload?.prompt || '')).text" />
            </div>
          </article>
          <AgentProposal v-for="proposal in proposalsFor(run.id)" :key="proposal.id" :proposal="proposal" />
          </template>
        </VirtualHistory>
        <div v-if="!workshop" class="conversation-recommendations">
          <button v-if="hasComposerDraft" type="button" class="recommendation-toggle"
            :aria-expanded="recommendationsExpanded" @click="recommendationsExpanded = !recommendationsExpanded">
            <Icon name="sparkle" :size="14" />{{ t('taskRecommendations') }}
            <Icon :name="recommendationsExpanded ? 'chevron_up' : 'chevron_down'" :size="13" />
          </button>
          <div v-show="!hasComposerDraft || recommendationsExpanded">
            <TaskRecommendations :disabled="!composer?.recommendationReady"
              @send="composer?.sendRecommendation($event)" @edit="composer?.editRecommendation($event)" />
          </div>
        </div>
        <p v-if="agent.streamError" class="turn-error" role="alert"><Icon name="error_circle" :size="14" />{{ agent.streamError.message }}</p>
      </div>
    </div>
    <Transition name="jump-pill">
      <button v-if="available && !atBottom" class="jump-latest" @click="bottom(true)"><Icon name="chevron_down" :size="14" />{{ t(unread ? 'newMessages' : 'jumpLatest') }}</button>
    </Transition>
    <div v-if="available" ref="composerDock" class="composer-dock">
      <div v-if="!workshop && workbench.appearance.showPet && agent.turns.length" class="composer-pet-rail">
        <BotSprite rail :motion="pet.motion" :aria-label="bot.botTitle" :title="bot.botTitle" @click="composer?.focus()" />
      </div>
      <Composer ref="composer" />
    </div>
  </section>
</template>

<style scoped>
.welcome-pet { --pet-width: 90px; }
.composer-pet-rail { container-type: inline-size; max-width: 780px; width: calc(100% - 48px); margin: 0 auto -2px; padding-left: 10px; pointer-events: none; }
.messages { overflow-anchor: none; }
.history-placeholder { min-height: 180px; display: grid; place-items: center; }
.history-older { display: block; margin: 4px auto 16px; border: 0; background: transparent; color: var(--yz-muted); font: inherit; cursor: pointer; }
:deep(.history-search-focus) { outline: 2px solid color-mix(in srgb, var(--yz-accent) 45%, transparent); outline-offset: 5px; border-radius: 4px; }
</style>
