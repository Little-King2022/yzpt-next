<script lang="ts">
/** Shared across cards so a history full of callbacks issues one delegation reload. */
let loading: Promise<unknown> | null = null
</script>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AgentMarkdown from '../agent/components/AgentMarkdown.vue'
import { useBot } from '../stores/bot'
import { useWorkbench } from '../stores/workbench'
import { useAgentic } from './workspace'
import type { DelegationCallback } from './delegationCallback'

const props = defineProps<{ callback: DelegationCallback; time?: string | null }>()
const bot = useBot()
const workbench = useWorkbench()
const panel = useAgentic()

type Tone = 'done' | 'failed' | 'attention' | 'active'
const STATUS: Record<string, { key: TextKey; tone: Tone; icon: string }> = {
  completed: { key: 'completed', tone: 'done', icon: 'checkmark_circle' },
  failed: { key: 'failed', tone: 'failed', icon: 'error_circle' },
  interrupted: { key: 'interrupted', tone: 'failed', icon: 'error_circle' },
  cancelled: { key: 'cancelled', tone: 'failed', icon: 'error_circle' },
  budget_exhausted: { key: 'budget_exhausted', tone: 'failed', icon: 'error_circle' },
  waiting_approval: { key: 'waiting_approval', tone: 'attention', icon: 'warning' },
  waiting_input: { key: 'waiting_input', tone: 'attention', icon: 'warning' },
  paused: { key: 'paused', tone: 'attention', icon: 'warning' },
  queued: { key: 'queued', tone: 'active', icon: 'arrow_clockwise' },
  running: { key: 'running', tone: 'active', icon: 'arrow_clockwise' },
  waiting_job: { key: 'running', tone: 'active', icon: 'arrow_clockwise' },
}
const status = computed(() => {
  const known = STATUS[props.callback.status]
  return known
    ? { label: t(known.key), tone: known.tone, icon: known.icon }
    : { label: props.callback.status, tone: 'active' as Tone, icon: 'arrow_clockwise' }
})

const delegation = computed(() =>
  bot.delegations.find((item) => item.conversation_id === props.callback.conversationId),
)
onMounted(() => {
  if (props.callback.conversationId && !delegation.value && !bot.delegations.length) {
    loading ??= bot.loadDelegations().catch(() => undefined).finally(() => (loading = null))
  }
})
function openConversation() {
  const item = delegation.value
  if (item) void workbench.perform(() => bot.openDelegation(item))
}

const clock = computed(() => {
  const at = props.time ? new Date(props.time) : null
  return at && !Number.isNaN(at.getTime())
    ? at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : ''
})

const imageExt = /\.(png|jpe?g|webp|gif|bmp|tiff?)$/i
function artifactIcon(path: string) {
  return imageExt.test(path) ? 'image' : 'document'
}

const summaryEl = ref<HTMLElement | null>(null)
const summaryOpen = defineModel<boolean>('summaryOpen', { default: false })
const summaryOverflow = ref(false)
async function measure() {
  await nextTick()
  const el = summaryEl.value
  summaryOverflow.value = !!el && el.scrollHeight > el.clientHeight + 4
}
onMounted(measure)
watch(() => props.callback.summary, measure)
</script>

<template>
  <section class="delegation-callback" :class="status.tone" data-testid="delegation-callback">
    <header class="dc-head">
      <span class="dc-badge"><Icon name="branch_fork" :size="13" /></span>
      <span class="dc-kind">{{ t('delegationCallback') }}</span>
      <span class="dc-project" :title="callback.project">{{ callback.project }}</span>
      <span class="dc-status" :class="status.tone"><Icon :name="status.icon" :size="13" />{{ status.label }}</span>
      <span class="spacer" />
      <time v-if="clock" class="dc-time">{{ clock }}</time>
      <button
        v-if="delegation"
        type="button"
        class="dc-open"
        :title="callback.conversationId"
        @click="openConversation"
      >
        {{ t('openConversation') }}<Icon name="arrow_right" :size="13" />
      </button>
    </header>

    <h4 v-if="callback.title" class="dc-title">{{ callback.title }}</h4>

    <div
      v-if="callback.summary"
      ref="summaryEl"
      class="dc-summary"
      :class="{ clamped: !summaryOpen, faded: !summaryOpen && summaryOverflow }"
    >
      <AgentMarkdown :text="callback.summary" :copyable="false" />
    </div>
    <button
      v-if="callback.summary && (summaryOverflow || summaryOpen)"
      type="button"
      class="dc-more"
      :aria-expanded="summaryOpen"
      @click="summaryOpen = !summaryOpen"
    >
      {{ t(summaryOpen ? 'showLessText' : 'showMoreText') }}
      <Icon :name="summaryOpen ? 'chevron_up' : 'chevron_down'" :size="12" />
    </button>

    <ul v-if="callback.artifacts.length || callback.surfaces.length" class="dc-outputs">
      <li v-for="item in callback.artifacts" :key="item.id">
        <button
          type="button"
          class="dc-chip"
          :title="item.path"
          @click="panel.openPreview({ kind: 'artifact', id: item.id })"
        >
          <Icon :name="artifactIcon(item.path || item.name)" :size="13" />
          <span>{{ item.name || item.path }}</span>
        </button>
      </li>
      <li v-for="(name, index) in callback.surfaces" :key="'s' + index">
        <span class="dc-chip static"><Icon name="apps" :size="13" /><span>{{ name }}</span></span>
      </li>
    </ul>

    <details v-if="callback.goal" class="dc-goal">
      <summary>
        <Icon name="chevron_down" :size="12" class="dc-goal-chevron" />{{ t('delegationGoal') }}
      </summary>
      <p>{{ callback.goal }}</p>
    </details>

  </section>
</template>

<style scoped>
.delegation-callback {
  --dc-tone: var(--yz-accent);
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  max-width: 720px;
  margin: 2px 0 6px;
  padding: 12px 16px 12px 18px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
  overflow: hidden;
  animation: agent-enter 260ms var(--yz-ease-spring);
}
.delegation-callback::before {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--dc-tone);
}
.delegation-callback.failed { --dc-tone: var(--yz-danger); }
.delegation-callback.attention { --dc-tone: var(--yz-info); }
.delegation-callback.active { --dc-tone: var(--yz-warning); }

.dc-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 12.5px;
  line-height: 1.4;
}
.dc-badge {
  display: inline-grid;
  place-items: center;
  width: 22px;
  height: 22px;
  flex: none;
  border-radius: 50%;
  color: var(--dc-tone);
  background: color-mix(in srgb, var(--dc-tone) 12%, var(--yz-panel));
}
.dc-kind {
  flex: none;
  color: var(--yz-muted);
}
.dc-project {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
  color: var(--yz-text);
}
.dc-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  padding: 1px 8px 1px 6px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--dc-tone);
  background: color-mix(in srgb, var(--dc-tone) 11%, var(--yz-panel));
}
.spacer { flex: 1; }
.dc-open {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex: none;
  border: 0;
  padding: 3px 8px;
  border-radius: var(--yz-radius);
  background: transparent;
  color: var(--yz-muted);
  font: inherit;
  cursor: pointer;
  transition: background 140ms var(--yz-ease), color 140ms var(--yz-ease);
}
.dc-open:hover {
  background: var(--yz-hover);
  color: var(--yz-text);
}

.dc-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--yz-text);
  overflow-wrap: anywhere;
}

.dc-summary {
  position: relative;
  font-size: 13.5px;
  color: var(--yz-text);
}
.dc-summary.clamped {
  max-height: 168px;
  overflow: hidden;
}
.dc-summary.faded {
  -webkit-mask-image: linear-gradient(to bottom, #000 62%, transparent);
  mask-image: linear-gradient(to bottom, #000 62%, transparent);
}
.dc-summary :deep(> *:first-child) { margin-top: 0; }
.dc-summary :deep(> *:last-child) { margin-bottom: 0; }

.dc-more {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  align-self: flex-start;
  margin-top: -4px;
  border: 0;
  padding: 2px 4px;
  background: transparent;
  color: var(--yz-accent);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.dc-outputs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.dc-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 320px;
  padding: 4px 10px 4px 8px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
  color: var(--yz-text);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 140ms var(--yz-ease), background 140ms var(--yz-ease);
}
.dc-chip > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dc-chip .icon { color: var(--yz-muted); flex: none; }
.dc-chip:not(.static):hover {
  border-color: var(--yz-border-strong);
  background: var(--yz-hover);
}
.dc-chip.static { cursor: default; }

.dc-goal {
  border-top: 1px solid color-mix(in srgb, var(--yz-border) 70%, transparent);
  padding-top: 6px;
  font-size: 12px;
  color: var(--yz-muted);
}
.dc-goal summary {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  list-style: none;
  user-select: none;
}
.dc-goal summary::-webkit-details-marker { display: none; }
.dc-goal-chevron {
  transform: rotate(-90deg);
  transition: transform 160ms var(--yz-ease);
}
.dc-goal[open] .dc-goal-chevron { transform: none; }
.dc-goal p {
  margin: 6px 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.65;
  color: var(--yz-text);
  user-select: text;
}

.dc-time {
  flex: none;
  font-size: 11px;
  color: var(--yz-faint);
  font-variant-numeric: tabular-nums;
}
</style>
