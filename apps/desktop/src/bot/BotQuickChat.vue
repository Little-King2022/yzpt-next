<script setup lang="ts">
import { computed, ref, toRef, watch } from 'vue'
import { useDictation } from '../agentic/useDictation'
import { useAgent, type AgentRun } from '../stores/agent'
import { useBot } from '../stores/bot'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { submitsPrompt } from '../workbench/mode'
import { parseChannelPrompt } from '../agentic/channelPrompt'
import { parseDelegationCallback } from '../agentic/delegationCallback'
import { parseActionPrompt } from '../agentic/openui/actions'
import { format, t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const agent = useAgent(), bot = useBot(), runs = useRuns(), workbench = useWorkbench()
const input = ref<HTMLTextAreaElement>()
const { dictation, finishing, toggleVoice } = useDictation(input, toRef(agent, 'quickDraft'))
const voice = () => workbench.perform(toggleVoice)
const history = ref<HTMLElement>()
const recent = computed(() => agent.botTurns.slice(-3))
watch(() => ({ revision: agent.followingRevision, entries: recent.value.map(run => [run.id, run.status] as const) }), ({ entries }) => {
  for (const [id, status] of entries) {
    const transcript = agent.transcripts.get(id)
    if (['running', 'queued', 'waiting_job'].includes(status) || !transcript || !['finished', 'error'].includes(transcript.status))
      agent.follow(id)
  }
}, { immediate: true })

function excerpt(value: string) {
  const line = value.replace(/\s+/g, ' ').trim()
  if (line.length <= 54) return line
  const prefix = line.slice(0, 53)
  const sentence = prefix.match(/^(.{20,}[。！？!?])/u)
  return sentence ? sentence[1] : prefix + '…'
}
const statusIcons: Record<AgentRun['status'], string> = {
  queued: 'thinking_orbit', running: 'thinking_orbit', waiting_job: 'thinking_orbit',
  waiting_input: 'chat', waiting_approval: 'hand_left', paused: 'pause', completed: 'checkmark_circle',
  failed: 'error_circle', cancelled: 'dismiss_circle', interrupted: 'warning', budget_exhausted: 'warning',
}
type PreviewRow = { key: string; user: boolean; text: string } | { key: string; status: AgentRun['status']; label: string }
const messages = computed(() => {
  const rows: PreviewRow[] = []
  for (const run of recent.value) {
    const prompt = parseChannelPrompt(run.prompt).text
    const callback = parseDelegationCallback(prompt)
    if (!run.answer_continuation && prompt) rows.push({
      key: run.id + '-prompt', user: !callback,
      text: excerpt(callback?.title || parseActionPrompt(prompt)?.message || prompt),
    })
    const transcript = agent.transcripts.get(run.id)
    const answer = transcript?.blocks.filter(block => block.kind === 'text' && block.text.trim()).at(-1)
    const reply = (answer?.kind === 'text' && answer.text) || transcript?.error ||
      (run.status === 'failed' || run.status === 'interrupted' ? run.message : '')
    if (reply) rows.push({ key: run.id, user: false, text: excerpt(reply) })
    for (const item of runs.controls) {
      if (item.run_id === run.id && item.action === 'input' && typeof item.payload?.prompt === 'string')
        rows.push({ key: item.request_id, user: true, text: excerpt(parseChannelPrompt(item.payload.prompt).text) })
    }
    if (!reply) rows.push({ key: run.id, status: run.status, label: run.message || t(run.status) })
  }
  return rows
})
watch(messages, () => {
  if (history.value) history.value.scrollTop = history.value.scrollHeight
}, { flush: 'post' })
function focus() {
  if (history.value) history.value.scrollTop = history.value.scrollHeight
  input.value?.focus({ preventScroll: true })
}
function send() { if (!dictation.value && !finishing.value) void workbench.perform(agent.sendQuickMessage) }
function keydown(event: KeyboardEvent) {
  if (!submitsPrompt(event)) return
  event.preventDefault()
  send()
}
defineExpose({ focus, voice })
</script>

<template>
  <div v-if="messages.length" ref="history" class="quick-history">
    <template v-for="row in messages" :key="row.key">
      <span v-if="'status' in row" class="quick-status" role="status" :aria-label="row.label" :title="row.label">
        <Icon :name="statusIcons[row.status]" :size="18" />
      </span>
      <p v-else :class="{ user: row.user }">{{ row.text }}</p>
    </template>
  </div>
  <form class="quick-composer" @submit.prevent="send">
    <textarea ref="input" v-model="agent.quickDraft" rows="1" :aria-label="format('botQuickInput', bot.botTitle)"
      :placeholder="format('botQuickInput', bot.botTitle)" :readonly="!!dictation || finishing" @keydown="keydown" />
    <button type="button" class="quick-voice" :aria-pressed="!!dictation" :disabled="finishing || agent.quickSending"
      :title="t(dictation ? 'stopRecording' : 'voiceInput')" :aria-label="t(dictation ? 'stopRecording' : 'voiceInput')" @click="voice">
      <span v-if="finishing" class="spinner small" /><Icon v-else :name="dictation ? 'stop' : 'mic'" :size="15" />
    </button>
    <button type="submit" class="quick-send" :disabled="!agent.quickDraft.trim() || agent.quickSending || !!dictation || finishing"
      :title="t('sendMessage')" :aria-label="t('sendMessage')"><Icon name="arrow_upload" :size="15" /></button>
  </form>
</template>

<style scoped>
.quick-history {
  display: flex;
  flex-direction: column;
  gap: 7px;
  max-height: min(145px, 26vh);
  overflow-y: auto;
  padding: 1px 2px 8px;
}
.quick-history, .quick-composer textarea { scrollbar-width: none; }
.quick-history p {
  align-self: flex-start;
  flex: none;
  margin: 0;
  color: var(--yz-text);
  font-size: var(--yz-fs-sm);
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.quick-history .user {
  align-self: flex-end;
  max-width: 90%;
  padding: 4px 8px;
  border-radius: 10px 10px 3px 10px;
  background: var(--yz-accent-soft);
}
.quick-status {
  display: inline-flex;
  align-self: flex-start;
  color: var(--yz-accent);
}
.quick-composer {
  display: flex;
  align-items: flex-end;
  gap: 4px;
  padding: 4px 4px 4px 9px;
  border-radius: 14px;
  background: color-mix(in srgb, var(--yz-accent-soft) 40%, var(--yz-panel));
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--yz-border) 65%, transparent);
}
.quick-composer:focus-within {
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--yz-accent) 29%, var(--yz-border));
}
.quick-composer textarea {
  min-width: 0;
  flex: 1;
  field-sizing: content;
  max-height: 56px;
  padding: 2px 0;
  resize: none;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--yz-text);
  font: inherit;
  font-size: var(--yz-fs-sm);
  line-height: 18px;
}
.quick-send, .quick-voice {
  display: grid;
  flex: none;
  place-items: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: var(--yz-accent);
  color: var(--yz-on-accent);
  cursor: pointer;
}
.quick-send:disabled { background: transparent; color: var(--yz-faint); cursor: default; }
.quick-voice { background: transparent; color: var(--yz-muted); }
.quick-voice:hover, .quick-voice[aria-pressed='true'] { color: var(--yz-accent); background: var(--yz-accent-soft); }
</style>
