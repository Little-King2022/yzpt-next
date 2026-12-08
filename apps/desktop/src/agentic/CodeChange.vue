<script setup lang="ts">
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { codeChangeDraftPath, type CodeChangeContent } from './agui'
import { useAgentic } from './workspace'
import { useWorkbench } from '../stores/workbench'
import { useRepairs } from '../stores/repairs'
import { toolIcon } from './toolNames'

const props = defineProps<{ change: CodeChangeContent; conversationId: string }>()
const panel = useAgentic()
const workbench = useWorkbench()
const expanded = defineModel<boolean>('expanded', { default: false })
const repair = ref<components['schemas']['RepairStatus']>()
const loadingRepair = ref(false)
const repairError = ref('')
const DiffViewer = defineAsyncComponent(() => import('./CodeDiffViewer.vue'))
const repairs = useRepairs()
const repairLabels: Record<string, TextKey> = {
  queued: 'codeRepairQueued',
  waiting: 'codeRepairQueued',
  applying: 'codeRepairApplying',
  verifying: 'codeRepairVerifying',
  restarting: 'codeRepairRestarting',
  applied: 'codeRepairApplied',
  rolled_back: 'codeRepairRolledBack',
  rejected: 'codeRepairRejected',
  rollback_failed: 'codeRepairRollbackFailed',
}
const patch = computed(() => repair.value?.diff || props.change.diff)
const truncated = computed(() => !repair.value?.diff && props.change.truncated)
const canExpand = computed(() => !!(patch.value || truncated.value || props.change.repairId))
const fileLabel = computed<TextKey | undefined>(() => {
  const { fileAction, fileMode } = props.change
  if (fileAction === 'copy') return 'codeFileCopied'
  if (fileAction === 'move') return 'codeFileMoved'
  if (fileAction === 'delete' && fileMode === 'trash') return 'codeFileTrashed'
  if (fileAction === 'delete' && fileMode === 'permanent') return 'codeFileDeleted'
  return undefined
})
const repairPhase = computed(() => props.change.repairId ? repairs.phase(props.change.repairId) : undefined)
const stateLabel = computed(() =>
  repairLabels[repairPhase.value || repair.value?.state || props.change.repairState || ''] || fileLabel.value)
const fileIcon = computed(() => props.change.fileAction ? toolIcon(`code_${props.change.fileAction}_file`) : 'code')

watch([() => props.change.repairId, () => props.change.path], () => {
  repair.value = undefined
}, { flush: 'sync' })
watch(
  [expanded, () => workbench.connected, () => props.change.repairId, () => props.change.path],
  async ([open, connected, id, path], _, onCleanup) => {
    repairError.value = ''
    loadingRepair.value = !!(open && connected && id)
    // The repair state comes from the shared repair store; only an expanded card needs its diff.
    if (!open || !connected || !id) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    try {
      const result = unwrap(await api().GET('/api/v1/agent/backend-repairs/{repair_id}', {
        params: { path: { repair_id: id }, query: open ? { path } : undefined },
        signal: controller.signal,
      }))
      if (!controller.signal.aborted) repair.value = { ...result, diff: result.diff ?? repair.value?.diff }
    } catch (error) {
      if (!controller.signal.aborted)
        repairError.value = error instanceof Error ? error.message : t('previewFailed')
    } finally {
      if (!controller.signal.aborted) loadingRepair.value = false
    }
  }, { immediate: true },
)
const draftPath = computed(() => codeChangeDraftPath(props.change))
const counts = computed(() => {
  if (truncated.value) return { added: 0, removed: 0 }
  let added = 0
  let removed = 0
  const hunk = /^@@ /m.exec(patch.value)
  if (hunk) {
    for (const line of patch.value.slice(hunk.index).split('\n')) {
      if (line.startsWith('+')) added += 1
      if (line.startsWith('-')) removed += 1
    }
  }
  return { added, removed }
})
function openDraft() {
  if (draftPath.value)
    panel.openPreview({ kind: 'code-draft', conversationId: props.conversationId, path: draftPath.value })
}
</script>

<template>
  <section class="code-change" :aria-label="t('codeChanges')">
    <div class="change-bar">
      <component
        :is="canExpand ? 'button' : 'div'"
        :type="canExpand ? 'button' : undefined"
        class="change-toggle"
        :class="{ 'can-expand': canExpand }"
        :aria-expanded="canExpand ? expanded : undefined"
        @click="canExpand && (expanded = !expanded)"
      >
        <Icon v-if="canExpand" :name="expanded ? 'chevron_down' : 'chevron_right'" :size="13" />
        <Icon :name="fileIcon" :size="15" />
        <span class="code-path">{{ change.path }}</span>
        <span v-if="counts.added" class="added">+{{ counts.added }}</span>
        <span v-if="counts.removed" class="removed">−{{ counts.removed }}</span>
      </component>
      <span v-if="stateLabel" class="change-state" role="status">{{ t(stateLabel) }}</span>
      <button
        v-if="workbench.workspace.path && draftPath"
        type="button"
        class="agent-icon-button small"
        :aria-label="t('codeDraftOpen')"
        :title="t('codeDraftOpen')"
        @click="openDraft"
      >
        <Icon name="edit" :size="15" />
      </button>
    </div>
    <template v-if="canExpand && expanded">
      <DiffViewer v-if="patch" :patch="patch" :truncated="truncated" />
      <p v-if="loadingRepair && !patch" class="diff-note" role="status">{{ t('previewLoading') }}</p>
      <p v-else-if="repairError" class="diff-note" role="alert">{{ repairError }}</p>
      <p v-else-if="truncated" class="diff-note">{{ t('codeDiffTruncated') }}</p>
      <p v-else-if="!patch" class="diff-note">{{ t('codeDiffEmpty') }}</p>
    </template>
  </section>
</template>

<style scoped>
.code-change {
  min-width: 0;
  margin: 8px 0;
  overflow: hidden;
  border: 1px solid var(--yz-border);
  border-radius: 9px;
  background: var(--yz-panel);
}
.change-bar, .change-toggle {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 7px;
}
.change-bar { padding: 3px 7px 3px 2px; }
.change-toggle {
  flex: 1;
  padding: 5px 6px;
  border: 0;
  color: var(--yz-muted);
  background: transparent;
  font-size: 12px;
  text-align: left;
}
.change-toggle.can-expand { cursor: pointer; }
.change-toggle :deep(svg) { flex: none; }
.code-path {
  margin-inline-end: auto;
  overflow: hidden;
  color: var(--yz-text);
  font-family: Consolas, 'Cascadia Mono', monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.change-toggle .added, .change-toggle .removed { font-variant-numeric: tabular-nums; }
.added { color: var(--yz-accent); }
.removed { color: var(--yz-danger); }
.change-state {
  flex: none;
  padding-inline: 5px;
  color: var(--yz-muted);
  font-size: 11px;
}
.diff-note { margin: 0; padding: 6px 10px; color: var(--yz-muted); font-size: 12px; }
</style>
