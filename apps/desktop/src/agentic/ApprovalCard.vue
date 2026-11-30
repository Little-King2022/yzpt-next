<script setup lang="ts">
import { computed } from 'vue'
import type { components } from '../api/schema'
import Icon from '../app/Icon.vue'
import { t, type TextKey } from '../app/i18n'
import { useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'

const props = defineProps<{ run: components['schemas']['AgentRunView'] }>()
const agent = useAgent()
const workbench = useWorkbench()
const paths = computed(() =>
  (props.run.pending_approvals ?? []).flatMap((item) => {
    const listed = item.metadata?.paths ?? item.metadata?.items
    return Array.isArray(listed) ? listed.map(String) : []
  }),
)
/** Approval kinds raised by tools; permanent deletion stays the default presentation. */
const KINDS: Record<string, { title: TextKey; approve: TextKey; decline: TextKey; icon: string; danger: boolean }> = {
  permanent_delete: { title: 'permanentDeleteApproval', approve: 'approvePermanentDelete', decline: 'keepFiles', icon: 'delete', danger: true },
  cv_runtime_install: { title: 'cvRuntimeInstallApproval', approve: 'approveInstall', decline: 'declineAction', icon: 'arrow_download', danger: false },
  cv_dinov3_download: { title: 'cvDinov3DownloadApproval', approve: 'approveDownload', decline: 'declineAction', icon: 'arrow_download', danger: false },

  cv_sam3_annotation: { title: 'cvSam3Approval', approve: 'cvSam3Approve', decline: 'declineAction', icon: 'arrow_download', danger: false },
  cv_set_default: { title: 'cvSetDefaultApproval', approve: 'approveSwitch', decline: 'declineAction', icon: 'arrow_swap', danger: false },
  cv_delete_task: { title: 'cvDeleteTaskApproval', approve: 'approvePermanentDelete', decline: 'keepFiles', icon: 'delete', danger: true },
  cv_delete_model: { title: 'cvDeleteModelApproval', approve: 'approvePermanentDelete', decline: 'keepFiles', icon: 'delete', danger: true },
  cv_delete_dataset: { title: 'cvDeleteDatasetApproval', approve: 'approvePermanentDelete', decline: 'keepFiles', icon: 'delete', danger: true },
}
const kind = computed(() => {
  const action = String(props.run.pending_approvals?.[0]?.metadata?.action ?? 'permanent_delete')
  return KINDS[action] ?? KINDS.permanent_delete
})
function decide(approved: boolean) {
  return workbench.perform(() => agent.resolveApproval(props.run, approved))
}
</script>

<template>
  <section class="approval-card" :class="{ neutral: !kind.danger }" role="group" :aria-label="t(kind.title)">
    <header><Icon :name="kind.icon" :size="15" />{{ t(kind.title) }}</header>
    <ul>
      <li v-for="path in paths" :key="path">{{ path }}</li>
    </ul>
    <footer>
      <button type="button" class="button" :disabled="agent.submitting" @click="decide(false)">{{ t(kind.decline) }}</button>
      <button type="button" class="button primary" :class="{ danger: kind.danger }" :disabled="agent.submitting" @click="decide(true)">{{ t(kind.approve) }}</button>
    </footer>
  </section>
</template>

<style scoped>
.approval-card {
  display: grid;
  gap: 8px;
  max-width: 560px;
  margin-block: 10px;
  padding: 12px 14px;
  border: 1px solid color-mix(in srgb, var(--yz-danger) 35%, var(--yz-border));
  border-radius: 10px;
  background: var(--yz-danger-soft);
}
.approval-card.neutral {
  border-color: color-mix(in srgb, var(--yz-info) 35%, var(--yz-border));
  background: var(--yz-info-soft);
}
header {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}
ul {
  display: grid;
  gap: 3px;
  margin: 0;
  padding: 0;
  list-style: none;
  font-family: Consolas, 'Cascadia Mono', monospace;
  font-size: 12px;
  overflow-wrap: anywhere;
}
footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
