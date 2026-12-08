<script setup lang="ts">
import { computed, provide, ref } from 'vue'
import { BuiltinActionType, provideFormName, Renderer, type ActionEvent, type OpenUIError } from '@openuidev/vue-lang'
import type { SurfaceContent } from './agui'
import { library, NAVIGATION_COMPONENTS } from './openui/library'
import { formValues, OPENUI_SCOPE_KEY, OPENUI_VIEW_KEY } from './openui/actions'
import { webUrl } from './webSources'
import { api, homeScope, modelopsScope, scopeHeader, unwrap, type AgentScope } from '../api/client'
import { useAgent } from '../stores/agent'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const props = defineProps<{ surface: SurfaceContent; draft?: boolean }>()
// Standalone controls have no form. A nested OpenUiForm supplies its own name.
provideFormName(ref<string>())
const state = computed(() => useAgent().surfaceView(props.surface.run_id, props.surface.surface_id, props.surface.version))
provide(OPENUI_VIEW_KEY, computed(() => state.value.ui))
const submitted = computed(() => state.value.submitted)
const busy = computed(() => state.value.busy)
const workbench = useWorkbench()

/** Pure navigation menus render as bare buttons instead of a framed card. */
const calls = computed(() => [...props.surface.program.matchAll(/\b([A-Z]\w*)\(/g)].map((match) => match[1]))
const delegationSurface = computed(
  () =>
    calls.value.includes('BotDelegations') &&
    calls.value.every((name) => name === 'Stack' || name === 'BotDelegations'),
)
const navigation = computed(() => {
  if (delegationSurface.value) return false
  const links = calls.value.filter((name) => NAVIGATION_COMPONENTS.has(name))
  return !props.draft && links.length > 0 && calls.value.every((name) => name === 'Stack' || NAVIGATION_COMPONENTS.has(name))
})

function surfaceScope(): AgentScope | null {
  const runId = props.surface.run_id
  const conversationId =
    props.surface.conversation_id ||
    useRuns().runs.find((item) => item.id === runId)?.conversation_id ||
    ''
  if (homeScope.runs.has(runId) || (conversationId && homeScope.sessions.has(conversationId))) return 'home'
  if (modelopsScope.runs.has(runId) || (conversationId && modelopsScope.sessions.has(conversationId)))
    return 'modelops'
  return useAgent().conversationScope
}
provide(
  OPENUI_SCOPE_KEY,
  computed(() => surfaceScope() ?? undefined),
)

async function send(event: ActionEvent) {
  const current = state.value
  current.busy = true
  try {
    const context = event.params?.context
    const scope = surfaceScope()
    const run = unwrap(
      await api().POST('/api/v1/agent/runs/{run_id}/openui/{surface_id}/actions', {
        params: { path: { run_id: props.surface.run_id, surface_id: props.surface.surface_id } },
        headers: scopeHeader(scope),
        body: {
          request_id: crypto.randomUUID(),
          message: event.humanFriendlyMessage,
          context: typeof context === 'string' && context ? context : null,
          form_name: event.formName ?? null,
          form_state: formValues(event.formState, event.formName),
        },
      }),
    )
    useRuns().upsert(run, scope)
    current.submitted = true
  } finally {
    current.busy = false
  }
}

function onAction(event: ActionEvent) {
  if (props.draft || busy.value) return
  if (event.type === BuiltinActionType.OpenUrl) {
    const url = webUrl(event.params?.url)
    if (url) void workbench.perform(() => window.yzpt.shell.openExternal(url.href))
  } else if (event.type === BuiltinActionType.ContinueConversation && event.humanFriendlyMessage) {
    void workbench.perform(() => send(event))
  }
}

function onError(errors: OpenUIError[]) {
  if (errors.length && !props.draft) console.warn('openui render issues', props.surface.surface_id, errors)
}
</script>
<template>
  <section
    v-if="!surface.deleted"
    class="openui-surface"
    :class="{ 'surface-draft': draft, 'navigation-surface': navigation, 'delegation-surface': delegationSurface }"
    :data-surface="surface.surface_id"
    :aria-label="surface.title || (draft ? t('surfaceGenerating') : undefined)"
    :aria-busy="draft || busy"
  >
    <header v-if="(surface.title || draft) && !delegationSurface">
      <Icon name="board" :size="15" /><strong>{{ surface.title || t('surfaceGenerating') }}</strong>
      <span v-if="draft" class="spinner small" role="status" :aria-label="t('surfaceGenerating')" />
      <span v-if="submitted" class="status-tag completed">{{ t('surfaceSubmitted') }}</span>
    </header>
    <div :inert="draft || busy ? true : undefined">
      <Renderer
        :response="surface.program"
        :library="library"
        :is-streaming="!!draft"
        :initial-state="state.form"
        :on-state-update="value => { state.form = value }"
        :on-action="onAction"
        :on-error="onError"
      />
    </div>
  </section>
</template>
