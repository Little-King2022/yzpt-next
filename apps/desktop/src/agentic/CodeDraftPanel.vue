<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { confirmAction } from '../app/confirm'
import Icon from '../app/Icon.vue'
import { format, t } from '../app/i18n'
import { useAgentic } from './workspace'

const CodeEditor = defineAsyncComponent(() => import('./CodeEditor.vue'))
const props = defineProps<{ conversationId: string; path: string; draftKey: string; publishedVersion: string }>()
const panel = useAgentic()
const saved = ref<components['schemas']['CodeDraft']>()
const loading = ref(false), saving = ref(false)
const error = ref(''), acknowledged = ref(false)
const changedOnDisk = ref(false)
const language = computed(() => {
  if (/\.py$/i.test(props.path)) return 'python'
  if (/\.json$/i.test(props.path)) return 'json'
  if (/\.(md|markdown)$/i.test(props.path)) return 'markdown'
  return 'text'
})
const unsaved = computed(() => panel.unsavedCodeDrafts.get(props.draftKey))
const conflict = computed(() => changedOnDisk.value || !!(
  saved.value && unsaved.value && saved.value.content_hash !== unsaved.value.hash
))
const source = computed({
  get: () => unsaved.value?.source ?? saved.value?.source ?? '',
  set: (source) => {
    const base = unsaved.value?.base ?? saved.value?.source
    const hash = unsaved.value?.hash ?? saved.value?.content_hash
    if (base === undefined || !hash) return
    acknowledged.value = false
    if (source === base) panel.unsavedCodeDrafts.delete(props.draftKey)
    else panel.unsavedCodeDrafts.set(props.draftKey, { source, base, hash })
  },
})
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())

async function reload(discard = false) {
  if (loading.value || saving.value) return
  if (discard && unsaved.value) {
    const confirmed = await confirmAction(format('codeDraftReloadConfirm', props.path), t('codeDraftReload'), {
      confirmButtonText: t('codeDraftReload'),
      cancelButtonText: t('cancel'),
      type: 'warning',
    }).then(() => true, () => false)
    if (!confirmed || controller.signal.aborted) return
  }
  loading.value = true
  error.value = ''
  acknowledged.value = false
  try {
    saved.value = unwrap(await api().GET('/api/v1/agent/sessions/{session_id}/code-draft', {
      params: { path: { session_id: props.conversationId }, query: { path: props.path } },
      signal: controller.signal,
    }))
    changedOnDisk.value = false
    if (discard) panel.unsavedCodeDrafts.delete(props.draftKey)
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : t('previewFailed')
  } finally {
    loading.value = false
  }
}

async function save() {
  const draft = unsaved.value
  if (!draft || loading.value || saving.value || conflict.value) return
  saving.value = true
  error.value = ''
  const key = props.draftKey
  try {
    // Let a submitted save settle so switching panels cannot leave an ambiguous revision.
    saved.value = unwrap(await api().PUT('/api/v1/agent/sessions/{session_id}/code-draft', {
      params: { path: { session_id: props.conversationId } },
      body: { path: props.path, source: draft.source, expected_hash: draft.hash },
    }))
    const latest = panel.unsavedCodeDrafts.get(key)
    if (latest?.hash === draft.hash && latest.source === draft.source) panel.unsavedCodeDrafts.delete(key)
    acknowledged.value = true
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : t('error')
    if (cause && typeof cause === 'object' && 'code' in cause && cause.code === 'code_draft_conflict')
      changedOnDisk.value = true
  } finally {
    saving.value = false
  }
}
let seenVersion = props.publishedVersion
watch([() => props.publishedVersion, loading, saving], ([version, isLoading, isSaving]) => {
  if (!version || version === seenVersion || isLoading || isSaving) return
  seenVersion = version
  void reload()
})
onMounted(() => { void reload() })
</script>

<template>
  <section class="code-draft-panel" :aria-label="t('codeDraft')">
    <header class="code-draft-header">
      <Icon name="code" :size="16" />
      <strong>{{ path }}</strong>
      <button type="button" class="agent-icon-button small" :aria-label="t('codeDraftReload')"
        :title="t('codeDraftReload')" :disabled="loading || saving" @click="reload(true)">
        <Icon name="arrow_clockwise" :size="15" />
      </button>
      <button type="button" class="button small" :disabled="!unsaved || saving || loading || conflict" @click="save">
        <span v-if="saving" class="spinner small" />
        <Icon v-else name="save" :size="14" />
        {{ t('codeDraftSave') }}
      </button>
    </header>
    <div v-if="loading && !saved && !unsaved" class="code-draft-loading" role="status">
      <span class="spinner small" />{{ t('previewLoading') }}
    </div>
    <CodeEditor v-if="saved || unsaved" v-model="source" class="draft-source-editor"
      :label="path" :language="language" :read-only="saving || loading" allow-save-shortcut @save="save" />
    <p v-if="error || conflict" class="draft-feedback failed" role="alert">
      <Icon name="error_circle" :size="15" />{{ error || t('codeDraftConflict') }}
    </p>
    <p v-else-if="unsaved || acknowledged" class="draft-feedback" role="status">
      {{ t(unsaved ? 'codeDraftUnsaved' : 'codeDraftSaved') }}
    </p>
    <div v-if="!unsaved && saved?.diagnostics.length" class="draft-diagnostics">
      <h3>{{ t('codeDiagnostics') }}</h3>
      <ul>
        <li v-for="(diagnostic, index) in saved.diagnostics" :key="index">
          <code v-if="diagnostic.line">{{ diagnostic.line }}:{{ diagnostic.column }}</code>
          <span>{{ diagnostic.message }}</span>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.code-draft-panel { display: grid; min-width: 0; gap: 9px; }
.code-draft-header { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.code-draft-header > strong {
  flex: 1 1 130px;
  min-width: 0;
  overflow-wrap: anywhere;
  font: 600 12px/1.55 Consolas, 'Cascadia Mono', monospace;
}
.draft-source-editor { height: min(58vh, 620px); max-height: none; }
.code-draft-loading, .draft-feedback {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--yz-muted);
  font-size: 12px;
}
.draft-feedback.failed { color: var(--yz-danger); }
.draft-diagnostics h3 { margin: 0 0 5px; font-size: 12px; }
.draft-diagnostics ul { display: grid; gap: 5px; margin: 0; padding: 0; list-style: none; }
.draft-diagnostics li { display: flex; gap: 8px; color: var(--yz-muted); font-size: 12px; }
.draft-diagnostics code { white-space: nowrap; }
</style>
