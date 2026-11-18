<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useRuns } from '../stores/runs'
import { useDeveloper } from '../stores/developer'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSwitch from '../ui/YSwitch.vue'
import { eventSummary, STREAM_TYPES } from './agentEvents'

type AgentEvent = components['schemas']['AgentEventView']
const ACTIVE = ['queued', 'running', 'waiting_job']

const props = defineProps<{ source?: components['schemas']['AgentRunView'][] }>()
const runState = useRuns(),
  developer = useDeveloper()
const allRuns = computed(() => props.source ?? runState.runs)
const runQuery = ref(''),
  eventQuery = ref(''),
  showStream = ref(false),
  events = ref<AgentEvent[]>([]),
  expanded = ref(new Set<number>()),
  error = ref('')
const runs = computed(() => {
  const needle = runQuery.value.trim().toLowerCase()
  return [...allRuns.value]
    .filter(
      (run) =>
        !needle ||
        run.id.toLowerCase().includes(needle) ||
        run.prompt.toLowerCase().includes(needle),
    )
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
})
const selected = computed(() => allRuns.value.find((run) => run.id === developer.runId))
const types = computed(() => {
  const counts = new Map<string, number>()
  for (const event of events.value) counts.set(event.type, (counts.get(event.type) || 0) + 1)
  return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]))
})
const visible = computed(() => {
  const needle = eventQuery.value.trim().toLowerCase()
  return events.value.filter(
    (event) =>
      (showStream.value || !STREAM_TYPES.has(event.type)) &&
      (!needle ||
        event.type.toLowerCase().includes(needle) ||
        JSON.stringify(event.payload).toLowerCase().includes(needle)),
  )
})
let timer: ReturnType<typeof setTimeout> | undefined,
  generation = 0

async function load(runId: string, reset: boolean) {
  const current = generation
  if (reset) {
    events.value = []
    expanded.value = new Set()
  }
  try {
    // The endpoint pages by 1000; long runs with streaming fragments need several pages.
    for (let pages = 0; pages < 50; pages++) {
      const after = events.value.at(-1)?.event_id ?? 0
      const page = unwrap(
        await api().GET('/api/v1/agent/runs/{run_id}/events', {
          params: { path: { run_id: runId }, query: { after } },
        }),
      )
      if (current !== generation) return
      if (page.length) events.value = [...events.value, ...page]
      if (page.length < 1000) break
    }
    error.value = ''
  } catch (cause) {
    if (current === generation) error.value = cause instanceof Error ? cause.message : String(cause)
  }
}
function schedule() {
  clearTimeout(timer)
  const run = selected.value
  if (!run || !ACTIVE.includes(run.status)) return
  const current = generation
  timer = setTimeout(async () => {
    if (current !== generation) return
    await load(run.id, false)
    schedule()
  }, 1500)
}
watch(
  () => developer.runId,
  async (runId) => {
    generation++
    clearTimeout(timer)
    events.value = []
    if (!runId) return
    await load(runId, true)
    schedule()
  },
  { immediate: true },
)
watch(
  () => selected.value?.status,
  async (status, previous) => {
    // A run that just settled still has its final events to fetch.
    if (selected.value && previous && ACTIVE.includes(previous) && !ACTIVE.includes(status || ''))
      await load(selected.value.id, false)
    schedule()
  },
)
onUnmounted(() => {
  generation++
  clearTimeout(timer)
})
function toggle(id: number) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}
async function copyEvents() {
  await navigator.clipboard.writeText(JSON.stringify(visible.value, null, 2))
}
async function copyRun() {
  if (selected.value) await navigator.clipboard.writeText(JSON.stringify(selected.value, null, 2))
}
const clock = (value: string) =>
  // Listing every field: with only fractionalSecondDigits, Intl drops hour/minute/second.
  new Date(value).toLocaleTimeString('zh-CN', {
    hour12: false,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    fractionalSecondDigits: 3,
  })
const stamp = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
</script>
<template>
  <div class="dev-agentic">
    <aside class="dev-runs">
      <label class="search-box">
        <Icon name="search" :size="14" />
        <input v-model="runQuery" :placeholder="t('search')" :aria-label="t('search')" />
      </label>
      <div class="dev-run-list" data-testid="dev-run-list">
        <div v-if="!runs.length" class="dev-empty">
          <Icon name="sparkle" :size="24" /><span>{{ t('devNoRuns') }}</span>
        </div>
        <button
          v-for="run in runs"
          :key="run.id"
          class="dev-run"
          :class="{ active: run.id === developer.runId, child: !!run.parent_run_id }"
          @click="developer.runId = run.id"
        >
          <span class="dev-run-head">
            <span class="status-tag" :class="run.status">{{ t(run.status as TextKey) }}</span>
            <small class="mono muted">{{ stamp(run.created_at) }}</small>
          </span>
          <span class="dev-run-prompt">{{ run.prompt || run.id }}</span>
        </button>
      </div>
    </aside>
    <section class="dev-events">
      <div v-if="!selected" class="dev-empty">
        <Icon name="bug" :size="24" /><span>{{ t('devSelectRun') }}</span>
      </div>
      <template v-else>
        <dl class="dev-run-meta mono">
          <div>
            <dt>run</dt>
            <dd>{{ selected.id }}</dd>
          </div>
          <div>
            <dt>conversation</dt>
            <dd>{{ selected.conversation_id }}</dd>
          </div>
          <div v-if="selected.parent_run_id">
            <dt>parent</dt>
            <dd>{{ selected.parent_run_id }}</dd>
          </div>
          <div v-if="selected.error_code">
            <dt>error</dt>
            <dd class="danger">{{ selected.error_code }}</dd>
          </div>
          <div v-if="selected.message">
            <dt>message</dt>
            <dd>{{ selected.message }}</dd>
          </div>
          <div v-if="Object.keys(selected.usage || {}).length">
            <dt>usage</dt>
            <dd>{{ JSON.stringify(selected.usage) }}</dd>
          </div>
        </dl>
        <div class="dev-toolbar">
          <label class="search-box">
            <Icon name="search" :size="14" />
            <input v-model="eventQuery" :placeholder="t('search')" :aria-label="t('search')" />
          </label>
          <YSwitch v-model="showStream" :label="t('devStreamEvents')" />
          <span class="dev-types">
            <button
              v-for="[type, count] in types"
              :key="type"
              class="dev-type mono"
              @click="eventQuery = eventQuery === type ? '' : type"
            >
              {{ type }} <small>{{ count }}</small>
            </button>
          </span>
          <span class="dev-count mono">{{ visible.length }} / {{ events.length }}</span>
          <button
            class="icon-button"
            :title="t('refresh')"
            :aria-label="t('refresh')"
            @click="load(selected.id, true)"
          >
            <Icon name="arrow_sync" :size="16" />
          </button>
          <button
            class="icon-button"
            :title="t('devCopyEvents')"
            :aria-label="t('devCopyEvents')"
            @click="copyEvents"
          >
            <Icon name="copy" :size="16" />
          </button>
          <button
            class="icon-button"
            :title="t('devCopyRun')"
            :aria-label="t('devCopyRun')"
            @click="copyRun"
          >
            <Icon name="code" :size="16" />
          </button>
        </div>
        <div v-if="error" class="dev-error">{{ error }}</div>
        <div class="dev-event-list" data-testid="dev-event-list">
          <div v-for="event in visible" :key="event.event_id" class="dev-event">
            <button class="dev-event-row" @click="toggle(event.event_id)">
              <span class="mono muted">#{{ event.event_id }}</span>
              <span class="mono muted">{{ clock(event.at) }}</span>
              <span class="dev-event-type mono" :class="event.type.split('.').at(-1)">{{
                event.type
              }}</span>
              <span class="dev-event-summary">{{ eventSummary(event) }}</span>
            </button>
            <pre v-if="expanded.has(event.event_id)" class="dev-json">{{
              JSON.stringify(event.payload, null, 2)
            }}</pre>
          </div>
        </div>
      </template>
    </section>
  </div>
</template>
