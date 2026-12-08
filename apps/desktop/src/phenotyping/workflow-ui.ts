import { computed, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import { openEntityPage } from '../app/classicNavigation'
import { useAgentic } from '../agentic/workspace'
import { useWorkbenchMode } from '../stores/mode'
import { useWorkbench } from '../stores/workbench'
import type { components } from '../api/schema'

export type WorkflowVersion = components['schemas']['VersionedView']

export function openWorkflowEntity(type: string, id: string) {
  const workbench = useWorkbench()
  return workbench.perform(() =>
    openEntityPage(type, id, (page) => {
      if (useWorkbenchMode().mode === 'agentic') useAgentic().showDocument(page)
      else workbench.openDocument(page)
    }),
  )
}

export function useWorkflowRecords(options: { autoRefresh?: boolean } = {}) {
  const workbench = useWorkbench()
  const experimentId = computed(() => workbench.experimentId)
  const context = computed(() =>
    JSON.stringify([workbench.workspace.path, workbench.workspace.project?.id, experimentId.value]),
  )
  const history = ref<Record<string, WorkflowVersion[]>>({})
  let generation = 0

  async function refresh() {
    if (!experimentId.value) return
    const current = ++generation
    const records = unwrap(
      await api().GET('/api/v1/workflow/experiments/{experiment_id}', {
        params: { path: { experiment_id: experimentId.value } },
      }),
    )
    if (current === generation) history.value = records
  }

  watch(
    context,
    () => {
      generation++
      history.value = {}
      if (options.autoRefresh !== false) void workbench.perform(refresh)
    },
    { immediate: true, flush: 'sync' },
  )

  return { workbench, context, experimentId, history, refresh }
}
