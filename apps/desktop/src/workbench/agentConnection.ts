import { onUnmounted, watch } from 'vue'
import { useAgent } from '../stores/agent'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { useAgentic } from '../agentic/workspace'

/** Both workspaces need live Bot activity, including Classic's project launcher. */
export function useAgentConnection() {
  const agent = useAgent(), runs = useRuns(), workbench = useWorkbench(), panel = useAgentic()
  const mode = useWorkbenchMode()
  let activePath: string | null | undefined
  let refreshTask: Promise<unknown> | undefined
  watch(
    () => [
      workbench.workspace.path,
      workbench.connected && !workbench.workspaceLoad && !workbench.workspaceLoadError,
    ] as const,
    ([path, ready], _, onCleanup) => {
      if (!ready) {
        refreshTask = undefined
        return runs.stop()
      }
      let current = true
      onCleanup(() => {
        current = false
      })
      refreshTask = (async () => {
        if (path !== activePath) {
          activePath = path
          await agent.reset()
        }
        if (!current) return
        // Without a project the backend serves the Personal Bot (home) workspace.
        if (!path) panel.show('projects')
        else if (panel.tab === 'projects') panel.show('progress')
        await workbench.perform(agent.refresh)
        if (current && mode.mode === 'agentic' && !path && !agent.conversationId)
          await workbench.perform(agent.openBot)
      })()
      return refreshTask
    },
    { immediate: true },
  )
  watch(() => mode.mode, async next => {
    if (next !== 'agentic' || workbench.workspace.path) return
    await refreshTask
    if (mode.mode === 'agentic' && workbench.connected && !workbench.workspace.path && !agent.conversationId)
      await workbench.perform(agent.openBot)
  })
  onUnmounted(() => runs.stop())
  return () => refreshTask
}
