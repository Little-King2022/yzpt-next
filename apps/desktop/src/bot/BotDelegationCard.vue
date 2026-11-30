<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { format, t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { formatDuration, parseTime, useNow } from '../agentic/time'
import { useBot, type BotDelegationView } from '../stores/bot'
import { useWorkbench } from '../stores/workbench'

const props = defineProps<{ delegationIds: string[]; title?: string }>()
const bot = useBot()
const workbench = useWorkbench()
const clock = useNow()
const expanded = ref(true)

const ACTIVE_STATES = new Set(['queued', 'running', 'waiting_job'])
const ATTENTION_STATES = new Set(['waiting_approval', 'waiting_input'])
const FAILED_STATES = new Set(['failed', 'interrupted'])

const items = computed<BotDelegationView[]>(() => {
  const byId = new Map(bot.delegations.map((item) => [item.id, item]))
  const wanted = props.delegationIds
    .map((id) => byId.get(id))
    .filter((item): item is BotDelegationView => Boolean(item))
  return wanted
})

const anyMissing = computed(() =>
  props.delegationIds.some((id) => !bot.delegations.some((item) => item.id === id)),
)
const activeCount = computed(
  () => items.value.filter((item) => ACTIVE_STATES.has(item.status)).length,
)
const failedCount = computed(
  () => items.value.filter((item) => FAILED_STATES.has(item.status)).length,
)
const attentionCount = computed(
  () => items.value.filter((item) => ATTENTION_STATES.has(item.status)).length,
)
const anyActive = computed(() => activeCount.value > 0)

let pollTimer: ReturnType<typeof setInterval> | undefined

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function syncPolling() {
  if (anyActive.value || anyMissing.value) {
    if (!pollTimer) {
      pollTimer = setInterval(() => {
        void bot.loadDelegations().catch(() => undefined)
      }, 2000)
    }
  } else {
    stopPolling()
  }
}

onMounted(() => {
  if (!bot.delegations.length || anyMissing.value || anyActive.value) {
    void bot.loadDelegations().catch(() => undefined)
  }
  syncPolling()
})

watch([anyActive, anyMissing], () => syncPolling())
onBeforeUnmount(stopPolling)

const headerTitle = computed(() => {
  if (props.title) return props.title
  const count = items.value.length || props.delegationIds.length || 1
  return format('botSubagentCount', count)
})

const headerSummary = computed<{ text: string; tone: 'active' | 'failed' | 'attention' | 'done' }>(() => {
  if (!items.value.length) return { text: t('queued'), tone: 'active' }
  if (failedCount.value > 0) {
    return { text: format('botSubagentFailedCount', failedCount.value), tone: 'failed' }
  }
  if (attentionCount.value > 0) {
    return { text: format('botSubagentAttentionCount', attentionCount.value), tone: 'attention' }
  }
  if (activeCount.value > 0) {
    return { text: format('botSubagentRunningCount', activeCount.value), tone: 'active' }
  }
  return { text: t('completed'), tone: 'done' }
})

function itemElapsed(item: BotDelegationView): string {
  const start = parseTime(item.started_at || item.created_at)
  const end = ACTIVE_STATES.has(item.status)
    ? clock.value
    : parseTime(item.finished_at || item.updated_at)
  if (start === null || end === null || end < start) return ''
  return formatDuration(end - start).replace(/\.\d+/g, '')
}

const groupElapsed = computed(() => {
  if (!items.value.length) return ''
  const starts = items.value
    .map((item) => parseTime(item.started_at || item.created_at))
    .filter((v): v is number => v !== null)
  if (!starts.length) return ''
  const minStart = Math.min(...starts)
  const end = anyActive.value
    ? clock.value
    : Math.max(
        ...items.value
          .map((item) => parseTime(item.finished_at || item.updated_at) ?? minStart)
      )
  return formatDuration(Math.max(0, end - minStart)).replace(/\.\d+/g, '')
})

function displayTitle(item: BotDelegationView): string {
  if (item.title && item.title.trim()) return item.title.trim()
  const firstLine = (item.goal || '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find(Boolean) || t('agentToolDelegate')
  return firstLine.length > 42 ? firstLine.slice(0, 42) + '…' : firstLine
}

function cleanLine(raw: string | null | undefined): string {
  return String(raw || '')
    .replace(/[*_`#>]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function displaySubline(item: BotDelegationView): string {
  if (FAILED_STATES.has(item.status)) {
    return cleanLine(item.error_message || item.summary || t('failed'))
  }
  if (ACTIVE_STATES.has(item.status) || ATTENTION_STATES.has(item.status)) {
    return cleanLine(item.live_step || item.summary || t('agentWorking'))
  }
  return cleanLine(item.summary || item.goal)
}

function stateTone(item: BotDelegationView): 'active' | 'failed' | 'attention' | 'done' | 'muted' {
  if (FAILED_STATES.has(item.status)) return 'failed'
  if (ATTENTION_STATES.has(item.status)) return 'attention'
  if (ACTIVE_STATES.has(item.status)) return 'active'
  if (item.status === 'completed') return 'done'
  return 'muted'
}

const statusMap: Record<string, TextKey> = {
  queued: 'queued',
  running: 'running',
  waiting_job: 'waiting_job',
  waiting_approval: 'waiting_approval',
  waiting_input: 'waiting_input',
  completed: 'completed',
  failed: 'failed',
  cancelled: 'cancelled',
  interrupted: 'interrupted',
  paused: 'paused',
}

function stateLabel(item: BotDelegationView): string {
  const key = statusMap[item.status]
  return key ? t(key) : item.status
}

function openConversation(item: BotDelegationView) {
  void workbench.perform(() => bot.openDelegation(item))
}
</script>

<template>
  <div class="bot-subagent-group" data-testid="bot-delegations-card">
    <button
      type="button"
      class="subagent-group-head"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span class="subagent-avatars" :class="headerSummary.tone">
        <span
          v-for="(item, idx) in (items.length ? items.slice(0, 3) : [{ id: 'placeholder', target_kind: 'project' }])"
          :key="item.id + idx"
          class="subagent-avatar"
          :class="{ live: anyActive }"
        >
          <Icon :name="item.target_kind === 'modelops' ? 'brain_circuit' : 'sparkle'" :size="14" />
        </span>
      </span>
      <span class="subagent-head-main">
        <strong class="subagent-head-title">{{ headerTitle }}</strong>
        <span class="subagent-head-sub" :class="headerSummary.tone">{{ headerSummary.text }}</span>
      </span>
      <span class="spacer" />
      <span v-if="groupElapsed" class="subagent-head-elapsed">{{ groupElapsed }}</span>
      <Icon :name="expanded ? 'chevron_up' : 'chevron_down'" :size="14" class="subagent-head-chevron" />
    </button>

    <div v-show="expanded && items.length" class="subagent-card-box">
      <button
        v-for="item in items"
        :key="item.id"
        type="button"
        class="subagent-item-row"
        :data-delegation="item.id"
        @click="openConversation(item)"
      >
        <span class="subagent-row-avatar" :class="stateTone(item)">
          <Icon :name="item.target_kind === 'modelops' ? 'brain_circuit' : 'sparkle'" :size="15" />
          <i class="subagent-status-dot" :class="stateTone(item)" />
        </span>
        <span class="subagent-row-body">
          <span class="subagent-row-top">
            <strong class="subagent-row-title">{{ displayTitle(item) }}</strong>
            <span class="subagent-project-chip">{{ item.project_name }}</span>
          </span>
          <span class="subagent-row-sub" :class="stateTone(item)">
            {{ displaySubline(item) }}
          </span>
        </span>
        <span class="subagent-row-right">
          <span class="subagent-row-state" :class="stateTone(item)">{{ stateLabel(item) }}</span>
          <span v-if="itemElapsed(item)" class="subagent-row-time">{{ itemElapsed(item) }}</span>
          <Icon name="chevron_right" :size="13" class="subagent-row-arrow" />
        </span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.bot-subagent-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  margin: 2px 0 4px;
}

.subagent-group-head {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  border: 0;
  background: transparent;
  padding: 4px 2px;
  font: inherit;
  color: var(--yz-text);
  cursor: pointer;
  text-align: left;
  border-radius: var(--yz-radius);
  transition: background 140ms var(--yz-ease);
}
.subagent-group-head:hover {
  background: color-mix(in srgb, var(--yz-hover) 55%, transparent);
}

.subagent-avatars {
  display: inline-flex;
  align-items: center;
  flex: none;
}
.subagent-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: inline-grid;
  place-items: center;
  background: var(--yz-panel);
  border: 1.5px solid var(--yz-border-strong);
  box-shadow: 0 0 0 2px var(--ag-canvas, var(--yz-bg));
  color: #c77243;
}
.subagent-avatar + .subagent-avatar {
  margin-left: -8px;
}
.subagent-avatars.done .subagent-avatar {
  color: var(--yz-accent);
}
.subagent-avatars.failed .subagent-avatar {
  color: var(--yz-danger);
}
.subagent-avatar.live {
  color: var(--yz-warning);
  border-color: color-mix(in srgb, var(--yz-warning) 55%, var(--yz-border));
}

.subagent-head-main {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.subagent-head-title {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--yz-text);
}
.subagent-head-sub {
  font-size: 11.5px;
  line-height: 1.3;
  color: var(--yz-muted);
}
.subagent-head-sub.active {
  color: var(--yz-warning);
}
.subagent-head-sub.attention {
  color: var(--yz-info);
}
.subagent-head-sub.failed {
  color: var(--yz-danger);
}
.subagent-head-sub.done {
  color: var(--yz-accent);
}

.subagent-head-elapsed {
  font-size: 12.5px;
  color: var(--yz-muted);
  font-variant-numeric: tabular-nums;
  flex: none;
}
.subagent-head-chevron {
  color: var(--yz-muted);
  flex: none;
}

.subagent-card-box {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
  overflow: hidden;
}

.subagent-item-row {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 11px 14px;
  border: 0;
  border-bottom: 1px solid color-mix(in srgb, var(--yz-border) 75%, transparent);
  background: transparent;
  font: inherit;
  color: var(--yz-text);
  text-align: left;
  cursor: pointer;
  transition: background 140ms var(--yz-ease);
}
.subagent-item-row:last-child {
  border-bottom: 0;
}
.subagent-item-row:hover {
  background: var(--yz-subtle);
}

.subagent-row-avatar {
  position: relative;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  flex: none;
  display: inline-grid;
  place-items: center;
  background: var(--yz-subtle);
  border: 1px solid var(--yz-border);
  color: #c77243;
}
.subagent-row-avatar.done {
  color: var(--yz-accent);
}
.subagent-row-avatar.failed {
  color: #c77243;
}
.subagent-status-dot {
  position: absolute;
  right: -1px;
  bottom: -1px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 1.5px solid var(--yz-panel);
  background: var(--yz-faint);
}
.subagent-status-dot.active {
  background: var(--yz-warning);
  animation: subagent-pulse 1.5s ease-in-out infinite;
}
.subagent-status-dot.done {
  background: var(--yz-accent);
}
.subagent-status-dot.failed {
  background: #e53935;
}
.subagent-status-dot.attention {
  background: var(--yz-info);
}

@keyframes subagent-pulse {
  0%,
  100% {
    transform: scale(1);
    opacity: 1;
  }
  50% {
    transform: scale(1.18);
    opacity: 0.72;
  }
}

.subagent-row-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.subagent-row-top {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.subagent-row-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--yz-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.subagent-project-chip {
  flex: none;
  font-size: 11px;
  padding: 0 6px;
  border-radius: var(--yz-radius-sm);
  background: var(--yz-subtle);
  color: var(--yz-muted);
  border: 1px solid color-mix(in srgb, var(--yz-border) 80%, transparent);
}

.subagent-row-sub {
  font-size: 12px;
  color: var(--yz-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.subagent-row-sub.failed {
  color: var(--yz-danger);
}
.subagent-row-sub.attention {
  color: var(--yz-info);
}

.subagent-row-right {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
}
.subagent-row-state {
  color: var(--yz-muted);
  font-weight: 500;
}
.subagent-row-state.active {
  color: var(--yz-warning);
}
.subagent-row-state.failed {
  color: var(--yz-danger);
}
.subagent-row-state.done {
  color: var(--yz-accent);
}
.subagent-row-state.attention {
  color: var(--yz-info);
}
.subagent-row-time {
  color: var(--yz-text);
  font-variant-numeric: tabular-nums;
}
.subagent-row-arrow {
  color: var(--yz-faint);
  transition: transform 140ms var(--yz-ease), color 140ms var(--yz-ease);
}
.subagent-item-row:hover .subagent-row-arrow {
  transform: translateX(2px);
  color: var(--yz-text);
}
</style>
