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
import { useAgentic } from './workspace'
import { mt, type ModelopsKey } from '../modelops/zh-CN'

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
watch(
  composerDock,
  (node, _, onCleanup) => {
    if (!node) return
    const syncHeight = () => {
      const next = Math.ceil(node.getBoundingClientRect().height)
      if (!next || next === composerDockHeight.value) return
      const keepBottom = atBottom.value
      composerDockHeight.value = next
      if (keepBottom) void bottom()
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
    :class="{ 'has-composer': available }"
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
        <template v-for="run in available ? agent.turns : []" :key="run.id">
          <AgentTurn
            :run="run"
            :transcript="agent.transcript(run.id)"
            :observed-live="observedLive.has(run.id)"
          />
          <article v-for="input in inputsFor(run.id)" :key="input.request_id" class="turn">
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
        <TaskRecommendations v-if="!workshop" :disabled="!composer?.recommendationReady"
          @send="composer?.sendRecommendation($event)" @edit="composer?.editRecommendation($event)" />
        <p v-if="agent.streamError" class="turn-error" role="alert"><Icon name="error_circle" :size="14" />{{ agent.streamError.message }}</p>
      </div>
    </div>
    <Transition name="jump-pill">
      <button v-if="available && unread" class="jump-latest" @click="bottom(true)"><Icon name="chevron_down" :size="14" />{{ t('newMessages') }}</button>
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
.composer-pet-rail { container-type: inline-size; max-width: 780px; width: calc(100% - 76px); margin: 0 auto -2px; padding-left: 10px; pointer-events: none; }
</style>
