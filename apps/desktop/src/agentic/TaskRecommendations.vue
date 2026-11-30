<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, SCOPE_HEADER, unwrap } from '../api/client'
import type { components } from '../api/schema'
import Icon from '../app/Icon.vue'
import { t } from '../app/i18n'
import { BOT_CONVERSATION_ID, useAgent } from '../stores/agent'
import { useRuns } from '../stores/runs'
import { useWorkbenchMode } from '../stores/mode'
import { useWorkbench } from '../stores/workbench'

defineProps<{ disabled: boolean }>()
defineEmits<{ send: [text: string]; edit: [text: string] }>()
const agent = useAgent(),
  runs = useRuns(),
  workbench = useWorkbench(),
  mode = useWorkbenchMode()
const items = ref<components['schemas']['Recommendation'][]>([])
const retry = ref(0),
  failed = ref(false)
const host = ref<HTMLElement>()
const inView = ref(false),
  foreground = ref(!document.hidden)
let observer: IntersectionObserver | undefined
function visibilityChanged() {
  foreground.value = !document.hidden
}
onMounted(() => {
  if (!host.value) return
  observer = new IntersectionObserver(
    ([entry]) => {
      inView.value = entry.isIntersecting
    },
    {
      root: host.value.closest('.messages'),
    },
  )
  observer.observe(host.value)
  document.addEventListener('visibilitychange', visibilityChanged)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  document.removeEventListener('visibilitychange', visibilityChanged)
})
const request = computed(() => {
  const model = agent.composerModel
  if (!workbench.connected || !model || mode.mode !== 'agentic' || mode.libraryOpen ||
    mode.modelopsOpen || agent.conversationScope === 'modelops') return
  const run = agent.turns.at(-1)
  if (agent.conversationId && agent.conversationId !== BOT_CONVERSATION_ID && !run) return
  if (run && !['completed', 'failed'].includes(run.status)) return
  const global = agent.globalConversation || !workbench.workspace.path
  const selection = !global && !!workbench.workspace.path && agent.useSelection
  const binding = global
    ? runs.homeBinding
    : { workspace_id: runs.workspaceId, workspace_epoch: runs.workspaceEpoch }
  if (!binding.workspace_epoch) return
  const body: components['schemas']['RecommendationRequest'] = {
    ...binding,
    scene: run ? 'follow_up' : 'home',
    model_selection: { profile_id: model.profile_id, model_id: model.model_id },
    conversation_id: run ? agent.conversationId || null : null,
    run_id: run?.id || null,
    experiment_id: selection ? workbench.experimentId || null : null,
    observation_id: selection ? workbench.observationId || null : null,
  }
  return { body, global }
})
// Compare scalar request contents so unrelated Run events do not restart inference.
watch(
  [
    () => JSON.stringify(request.value),
    () => runs.recommendationRevision,
    retry,
    () => inView.value && foreground.value,
  ],
  ([key, revision, attempt, visible], [priorKey, priorRevision, priorAttempt], cleanup) => {
    if (key !== priorKey || revision !== priorRevision || attempt !== priorAttempt) {
      items.value = []
      failed.value = false
    }
    if (!visible || !request.value) return
    const { body, global } = request.value
    const controller = new AbortController()
    async function load(recheck = true) {
      try {
        const result = unwrap(
          await api().POST('/api/v1/agent/recommendations', {
            body,
            headers: global ? { [SCOPE_HEADER]: 'home' } : {},
            signal: controller.signal,
          }),
        )
        if (!controller.signal.aborted) {
          failed.value = false
          items.value = result.items
        }
      } catch (error) {
        if (controller.signal.aborted) return
        if (recheck && (error as { code?: string }).code === 'recommendations_changed') {
          await load(false)
          return
        }
        items.value = []
        failed.value = true
      }
    }
    const timer = setTimeout(load, 350)
    cleanup(() => {
      clearTimeout(timer)
      controller.abort()
    })
  },
  { immediate: true },
)
</script>
<template>
  <div
    ref="host"
    class="recommendation-slot"
    :class="{ 'recommendation-home': !agent.conversationId || (!agent.turns.length && agent.isBotConversation) }"
  >
    <div
      v-if="items.length"
      class="task-recommendations"
      role="group"
      :aria-label="t('taskRecommendations')"
    >
      <div
        v-for="(item, index) in items"
        :key="item.id"
        class="recommendation-entry"
        :style="{ '--reveal-delay': index * 55 + 'ms' }"
      >
        <div class="recommendation">
          <button
            type="button"
            class="suggestion"
            :disabled="disabled"
            @click="$emit('send', item.text)"
          >
            <span class="suggestion-arrow"><Icon name="arrow_right" :size="15" /></span>
            <span>{{ item.text }}</span>
          </button>
          <button
            type="button"
            class="recommendation-edit"
            :disabled="disabled"
            :aria-label="t('editRecommendation')"
            :title="t('editRecommendation')"
            @click="$emit('edit', item.text)"
          >
            <Icon name="edit" :size="14" />
          </button>
        </div>
      </div>
    </div>
    <button
      v-else-if="failed"
      type="button"
      class="header-action recommendation-retry"
      @click="retry++"
    >
      <Icon name="arrow_clockwise" :size="14" />{{ t('retryRecommendations') }}
    </button>
  </div>
</template>
<style scoped>
.recommendation-slot {
  min-height: 1px;
}
.task-recommendations {
  display: grid;
  justify-items: start;
  gap: 7px;
  margin-block: 12px 20px;
}
.recommendation-home .task-recommendations {
  max-width: 680px;
  margin: 22px auto 8px;
  grid-template-columns: repeat(auto-fit, minmax(min(235px, 100%), 1fr));
  gap: 10px;
  justify-items: stretch;
}
.recommendation-entry {
  display: grid;
  max-width: 100%;
  min-width: 0;
  animation: reveal-task 300ms cubic-bezier(0.2, 0.75, 0.25, 1) var(--reveal-delay) backwards;
}
@keyframes reveal-task {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
.recommendation {
  --task-edge: color-mix(in srgb, var(--yz-accent) 12%, var(--ag-line));
  display: flex;
  align-items: center;
  gap: 2px;
  padding-inline-end: 5px;
  border: 1px solid var(--task-edge);
  border-radius: 12px;
  background: var(--ag-sheet);
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease,
    transform 160ms ease;
}
.recommendation-home .recommendation {
  border-radius: 15px;
  background: linear-gradient(
    112deg,
    color-mix(in srgb, var(--yz-accent-soft) 36%, var(--ag-sheet)),
    var(--ag-sheet) 76%
  );
  box-shadow: 0 2px 6px color-mix(in srgb, var(--yz-text) 4%, transparent);
}
.recommendation:has(:enabled:hover),
.recommendation:focus-within {
  border-color: color-mix(in srgb, var(--yz-accent) 46%, var(--ag-line));
  box-shadow: 0 4px 12px color-mix(in srgb, var(--yz-accent) 10%, transparent);
  transform: translateY(-1px);
}
.suggestion,
.recommendation-edit {
  display: flex;
  align-items: center;
  background: transparent;
  border: 0;
  cursor: pointer;
}
.suggestion {
  flex: 1;
  align-self: stretch;
  min-width: 0;
  gap: 9px;
  padding: 8px 4px 8px 11px;
  border-radius: inherit;
  text-align: start;
  overflow-wrap: anywhere;
  color: var(--yz-text);
  font: inherit;
  line-height: 1.5;
}
.recommendation-home .suggestion {
  min-height: 54px;
  padding: 12px 4px 12px 13px;
}
.suggestion-arrow {
  flex: none;
  display: grid;
  place-items: center;
  color: var(--yz-accent);
  transition: transform 160ms ease;
}
.recommendation-home .suggestion-arrow {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--yz-accent-soft);
}
.suggestion:is(:hover, :focus-visible):enabled .suggestion-arrow {
  transform: translateX(2px);
}
.recommendation-edit {
  justify-content: center;
  flex: 0 0 28px;
  height: 28px;
  border-radius: 8px;
  color: var(--yz-muted);
  transition:
    color 160ms ease,
    background 160ms ease;
}
.recommendation-edit:is(:hover, :focus-visible):enabled {
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
}
.suggestion:disabled,
.recommendation-edit:disabled {
  opacity: 0.55;
  cursor: default;
}
.recommendation-retry {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-block: 12px;
}
:root[data-motion='reduced'] .recommendation-entry {
  animation: none;
}
:root[data-motion='reduced'] .recommendation:has(:enabled:hover),
:root[data-motion='reduced'] .recommendation:focus-within,
:root[data-motion='reduced'] .suggestion:is(:hover, :focus-visible):enabled .suggestion-arrow {
  transform: none;
}
</style>
