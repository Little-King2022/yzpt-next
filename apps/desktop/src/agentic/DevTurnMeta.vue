<script setup lang="ts">
import { computed, ref } from 'vue'
import type { AgentRun } from '../stores/agent'
import { useDeveloper } from '../stores/developer'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { formatTokens } from '../developer/tokens'

const props = defineProps<{ run: AgentRun }>()
const developer = useDeveloper()
const copied = ref(false)
const count = (key: string) => {
  const value = (props.run.usage || {})[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}
const tokens = computed(() => {
  const input = count('input_tokens') || count('request_tokens'),
    output = count('output_tokens') || count('response_tokens'),
    cache = count('cache_read_tokens')
  return { input, output, cache, total: input + output, requests: count('requests') }
})
const number = formatTokens
async function copy() {
  await navigator.clipboard.writeText(props.run.conversation_id)
  copied.value = true
  setTimeout(() => (copied.value = false), 1500)
}
</script>
<template>
  <span class="dev-turn-meta mono" data-testid="dev-turn-meta">
    <span class="dev-turn-session" :title="run.conversation_id">{{ run.conversation_id }}</span>
    <button type="button" class="agent-icon-button" data-testid="dev-copy-session"
      :title="t(copied ? 'copied' : 'devCopySessionId')" :aria-label="t(copied ? 'copied' : 'devCopySessionId')"
      @click="copy">
      <Icon :name="copied ? 'checkmark' : 'copy'" :size="13" />
    </button>
    <button type="button" class="agent-icon-button" data-testid="dev-open-run-log" :title="t('devAgenticLog')"
      :aria-label="t('devAgenticLog')" @click="developer.show('agentic', run.id)">
      <Icon name="bug" :size="13" />
    </button>
    <span class="dev-turn-tokens" data-testid="dev-turn-tokens"
      :title="`${t('devTokenInput')} ${number(tokens.input)} · ${t('devTokenOutput')} ${number(tokens.output)} · ${t('devTokenCache')} ${number(tokens.cache)} · ${t('devRequests')} ${tokens.requests}`">
      <Icon name="data_usage" :size="13" />{{ number(tokens.total) }}
      <small style="padding-left: 6px;">↑{{ number(tokens.input) }}&nbsp;/&nbsp;↓{{ number(tokens.output) }}</small>
    </span>
  </span>
</template>
<style scoped>
.dev-turn-meta {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px;
  min-width: 0;
  max-width: calc(100% - 6px);
  box-sizing: border-box;
  margin-left: 6px;
  padding-left: 8px;
  border-left: 1px solid var(--yz-border);
  color: var(--yz-faint);
  font-size: 11px;
}

.dev-turn-session {
  min-width: 0;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  user-select: text;
}

.dev-turn-tokens {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin: 0 4px;
  min-width: 0;
  max-width: 100%;
}

.dev-turn-tokens small {
  font-size: 10.5px;
}

.agent-icon-button {
  width: 22px;
  height: 22px;
}
</style>
