<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const emit = defineEmits<{ locate: [match: components['schemas']['AgentHistoryMatch']] }>()
const agent = useAgent(), workbench = useWorkbench()
const host = ref<HTMLElement>(), input = ref<HTMLInputElement>()
const opened = ref(false), query = ref(''), offset = ref(0), loading = ref(false), failed = ref(false)
const result = ref<components['schemas']['AgentHistorySearch'] | null>(null)
let request = 0
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined
async function show() { opened.value = true; await nextTick(); input.value?.focus(); input.value?.select() }
function key(event: KeyboardEvent) {
  if (event.defaultPrevented || event.isComposing || event.altKey) return
  if (!(host.value?.getBoundingClientRect().width)) return
  if (event.target instanceof Element && event.target.closest('[data-own-keys], [role="dialog"], [role="alertdialog"]')) return
  if ([...document.querySelectorAll('.el-dialog, [role="dialog"], [role="alertdialog"]')]
    .some(node => node.getBoundingClientRect().width > 0 && node.getBoundingClientRect().height > 0)) return
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f') { event.preventDefault(); void show() }
  else if (event.key === 'Escape' && opened.value) opened.value = false
}
watch(query, () => { offset.value = 0 })
watch([opened, query, offset, () => agent.historyScopeKey], () => {
  clearTimeout(timer)
  controller?.abort()
  const revision = ++request
  result.value = null
  failed.value = false
  loading.value = false
  if (!opened.value || !query.value.trim()) return
  loading.value = true
  timer = setTimeout(async () => {
    const current = new AbortController()
    controller = current
    try {
      const found = await agent.searchHistory(query.value.trim(), offset.value, current.signal)
      if (revision === request) result.value = found
    } catch {
      if (revision === request && !current.signal.aborted) failed.value = true
    } finally { if (revision === request) loading.value = false }
  }, 180)
})
watch(() => agent.historyScopeKey, () => { opened.value = false; query.value = '' })
onMounted(() => document.addEventListener('keydown', key))
onBeforeUnmount(() => { request++; clearTimeout(timer); controller?.abort(); document.removeEventListener('keydown', key) })
</script>
<template>
  <div ref="host" class="history-search">
    <button type="button" class="agent-icon-button" :aria-label="t('searchConversation')" :title="`${t('searchConversation')} (Ctrl+F)`" @click="show"><Icon name="search" :size="16" /></button>
    <section v-if="opened" class="history-search-popover" :aria-label="t('searchConversation')">
      <div class="history-search-input">
        <Icon name="search" :size="16" />
        <input ref="input" v-model="query" :aria-label="t('searchConversation')" @keydown.enter="result?.matches[0] && emit('locate', result.matches[0])" />
        <span v-if="loading" class="spinner small" />
        <button type="button" class="agent-icon-button" :aria-label="t('close')" @click="opened = false"><Icon name="dismiss" :size="14" /></button>
      </div>
      <p v-if="failed" role="alert">{{ t('historySearchFailed') }}</p>
      <ol v-else-if="result" class="history-search-results">
        <li v-for="(match, index) in result.matches" :key="`${match.run_id}:${match.block_id}:${match.offset}:${index}`">
          <button class="history-search-match" @click="emit('locate', match)">{{ match.text }}</button>
          <button type="button" class="agent-icon-button" :aria-label="t('agentCopyAnswer')" :title="t('agentCopyAnswer')" @click="workbench.perform(() => agent.copyAnswer(match.run_id))"><Icon name="copy" :size="14" /></button>
        </li>
      </ol>
      <footer v-if="result">
        <span>{{ offset + (result.matches.length ? 1 : 0) }}–{{ offset + result.matches.length }} / {{ result.total }}</span>
        <span class="spacer" />
        <button class="agent-icon-button" :disabled="!offset" :aria-label="t('previousPage')" @click="offset = Math.max(0, offset - 30)"><Icon name="chevron_left" :size="15" /></button>
        <button class="agent-icon-button" :disabled="offset + result.matches.length >= result.total" :aria-label="t('nextPage')" @click="offset += 30"><Icon name="chevron_right" :size="15" /></button>
      </footer>
    </section>
  </div>
</template>
<style scoped>
.history-search { position: relative; }
.history-search-popover { position: absolute; right: 0; top: 36px; z-index: 40; width: min(420px, 70vw); padding: 10px; border: 1px solid var(--yz-border); border-radius: 10px; background: var(--yz-panel); box-shadow: 0 10px 34px #0002; }
.history-search-input, footer { display: flex; align-items: center; gap: 8px; }
.history-search-input input { flex: 1; min-width: 0; background: var(--yz-subtle); border: 1px solid var(--yz-border); border-radius: 5px; padding: 6px 8px; color: var(--yz-text); }
.history-search-results { list-style: none; margin: 8px 0; padding: 0; max-height: 300px; overflow: auto; }
.history-search-results li { display: flex; gap: 4px; align-items: center; border-bottom: 1px solid var(--yz-border); }
.history-search-match { flex: 1; min-width: 0; border: 0; background: transparent; text-align: left; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--yz-text); padding: 10px 4px; font: inherit; max-height: 100px; overflow: hidden; cursor: pointer; }
.history-search-match:hover { background: var(--yz-hover); }
footer { color: var(--yz-muted); font-size: 12px; }
</style>
