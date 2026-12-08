<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, SCOPE_HEADER, unwrap } from '../api/client'
import type { components } from '../api/schema'
import Icon from '../app/Icon.vue'
import { useAgentic } from '../agentic/workspace'
import { useAgent } from '../stores/agent'
import { useModelops } from '../stores/modelops'
import { useRuns } from '../stores/runs'
import { mt } from './zh-CN'

const props = defineProps<{
  taskId: string
  fingerprint: string
  agentic?: boolean
}>()

const store = useModelops()
const agent = useAgent()
const runs = useRuns()
const panel = useAgentic()

type Recommendation = components['schemas']['Recommendation']
const items = ref<Recommendation[]>([])
const loading = ref(false)
const failed = ref(false)
const nonce = ref('')
let controller: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined

const model = computed(() => agent.composerModel)
const binding = computed(() => runs.modelopsBinding)
const ready = computed(
  () => !!props.taskId && !!model.value && !!binding.value.workspace_id && !!binding.value.workspace_epoch,
)

async function fetchAdvice(recheck = true) {
  if (!ready.value || !model.value) return
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  failed.value = false
  try {
    const body: components['schemas']['RecommendationRequest'] = {
      scene: 'modelops',
      task_id: props.taskId,
      workspace_id: binding.value.workspace_id,
      workspace_epoch: binding.value.workspace_epoch,
      model_selection: { profile_id: model.value.profile_id, model_id: model.value.model_id },
      refresh_nonce: nonce.value || null,
    }
    const result = unwrap(
      await api().POST('/api/v1/agent/recommendations', {
        body,
        headers: { [SCOPE_HEADER]: 'modelops' },
        signal: current.signal,
      }),
    )
    if (!current.signal.aborted) {
      items.value = result.items
      failed.value = false
    }
  } catch (error) {
    if (current.signal.aborted) return
    if (recheck && (error as { code?: string }).code === 'recommendations_changed') {
      await runs.syncModelops().catch(() => undefined)
      await fetchAdvice(false)
      return
    }
    items.value = []
    failed.value = true
  } finally {
    if (controller === current) loading.value = false
  }
}

function schedule(delay = 280) {
  clearTimeout(timer)
  if (!ready.value) return
  timer = setTimeout(() => void fetchAdvice(true), delay)
}

function regenerate() {
  nonce.value = String(Date.now())
  void fetchAdvice(true)
}

function send(text: string) {
  if (props.agentic) {
    store.askAgent(text, true)
  } else {
    void copy(text)
  }
}

function edit(text: string) {
  if (props.agentic) {
    store.askAgent(text, false)
  } else {
    void copy(text)
  }
}

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success(mt('copied'))
  } catch {
    // Clipboard unavailable.
  }
}

watch(
  () => [props.taskId, props.fingerprint, model.value?.profile_id, model.value?.model_id, binding.value.workspace_epoch],
  ([id, , profileId, modelId, epoch], prev) => {
    if (id !== prev?.[0]) {
      items.value = []
      nonce.value = ''
    }
    if (!id || !profileId || !modelId || !epoch) {
      controller?.abort()
      loading.value = false
      return
    }
    schedule()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  clearTimeout(timer)
  controller?.abort()
})
</script>

<template>
  <details :key="taskId" class="ai-advice">
    <summary class="advice-summary">
      <span class="sparkle-badge"><Icon name="sparkle" :size="15" /></span>
      <span class="advice-title">{{ mt('aiAdvice') }}</span>
      <span v-if="items.length" class="advice-count">{{ items.length }}</span>
      <Icon name="chevron_down" :size="14" class="fold-chevron" />
    </summary>
    <div class="advice-body">
      <div v-if="model" class="advice-head">
        <span class="status-tag">{{ model.model_id }}</span>
        <button
          type="button"
          class="button small"
          :disabled="loading || !ready"
          @click="regenerate"
        >
          <Icon name="arrow_clockwise" :size="14" :class="{ spin: loading }" />
          <span>{{ mt(items.length ? 'regenerateAdvice' : 'generateAdvice') }}</span>
        </button>
      </div>

      <div v-if="!model" class="advice-unconfigured">
        <span class="muted">{{ mt('modelUnconfigured') }}</span>
        <button type="button" class="button small" @click="panel.openSettings('model')">
          <Icon name="settings" :size="14" />{{ mt('configureModel') }}
        </button>
      </div>

      <div v-else-if="loading && !items.length" class="advice-skeleton" aria-busy="true">
        <div class="skeleton-bar" />
        <div class="skeleton-bar" />
        <div class="skeleton-bar short" />
      </div>

      <div v-else-if="failed && !items.length" class="advice-unconfigured">
        <span class="muted">{{ mt('adviceUnavailable') }}</span>
        <button type="button" class="button small" @click="regenerate">
          <Icon name="arrow_clockwise" :size="14" />{{ mt('retry') }}
        </button>
      </div>

      <div v-else-if="items.length" class="advice-list">
        <div v-for="item in items" :key="item.id" class="advice-row">
          <button
            type="button"
            class="advice-send"
            :title="mt(props.agentic ? 'sendToAgent' : 'copyPrompt')"
            @click="send(item.text)"
          >
            <span class="advice-arrow"><Icon name="arrow_right" :size="14" /></span>
            <span class="advice-text">{{ item.text }}</span>
          </button>
          <button
            type="button"
            class="agent-icon-button small advice-edit"
            :title="mt(props.agentic ? 'editInChat' : 'copyPrompt')"
            :aria-label="mt(props.agentic ? 'editInChat' : 'copyPrompt')"
            @click="edit(item.text)"
          >
            <Icon :name="props.agentic ? 'edit' : 'copy'" :size="14" />
          </button>
        </div>
      </div>
    </div>
  </details>
</template>

<style scoped>
.ai-advice {
  min-width: 0;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
}
.advice-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border-radius: inherit;
  list-style: none;
  cursor: pointer;
}
.advice-summary::-webkit-details-marker {
  display: none;
}
.advice-summary:focus-visible {
  outline: 2px solid var(--yz-accent);
  outline-offset: 2px;
}
.advice-count {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
}
.fold-chevron {
  flex: none;
  margin-left: auto;
  color: var(--yz-muted);
}
.ai-advice[open] .fold-chevron {
  transform: rotate(180deg);
}
.advice-body {
  display: grid;
  gap: 10px;
  padding: 0 12px 12px;
}
.advice-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.advice-title {
  color: var(--yz-text);
  font-size: var(--yz-fs-sm);
  font-weight: 600;
}
.sparkle-badge {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 7px;
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.advice-unconfigured {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border: 1px dashed var(--yz-border-strong);
  border-radius: 9px;
  background: var(--yz-panel);
}
.muted {
  color: var(--yz-muted);
  font-size: var(--yz-fs-sm);
}
.advice-skeleton {
  display: grid;
  gap: 8px;
}
.skeleton-bar {
  height: 36px;
  border-radius: 9px;
  background: linear-gradient(
    90deg,
    var(--yz-subtle) 25%,
    color-mix(in srgb, var(--yz-accent-soft) 50%, var(--yz-subtle)) 50%,
    var(--yz-subtle) 75%
  );
  background-size: 200% 100%;
  animation: advice-shimmer 1.4s infinite linear;
}
.skeleton-bar.short {
  width: 78%;
}
@keyframes advice-shimmer {
  to {
    background-position: -200% 0;
  }
}
.advice-list {
  display: grid;
  gap: 7px;
}
.advice-row {
  display: flex;
  align-items: center;
  gap: 4px;
  padding-right: 4px;
  border: 1px solid color-mix(in srgb, var(--yz-accent) 16%, var(--yz-border));
  border-radius: 10px;
  background: var(--yz-panel);
  transition:
    border-color 140ms var(--yz-ease),
    box-shadow 140ms var(--yz-ease),
    transform 140ms var(--yz-ease);
}
.advice-row:hover {
  border-color: color-mix(in srgb, var(--yz-accent) 45%, var(--yz-border));
  box-shadow: var(--yz-shadow-sm);
  transform: translateY(-1px);
}
.advice-send {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 38px;
  padding: 7px 6px 7px 11px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: var(--yz-text);
  font: inherit;
  font-size: var(--yz-fs-sm);
  text-align: left;
  cursor: pointer;
}
.advice-arrow {
  display: grid;
  place-items: center;
  flex: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
  transition: transform 140ms var(--yz-ease);
}
.advice-row:hover .advice-arrow {
  transform: translateX(2px);
}
.advice-text {
  line-height: 1.45;
  overflow-wrap: anywhere;
}
.advice-edit {
  flex: none;
  color: var(--yz-muted);
}
.advice-edit:hover {
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
}
.spin {
  animation: advice-spin 1s linear infinite;
}
@keyframes advice-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
