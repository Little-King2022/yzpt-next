<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import type { components } from '../api/schema'
import { api, homeScope, SCOPE_HEADER, unwrap } from '../api/client'
import { useDeveloper } from '../stores/developer'
import DeveloperContent from './DeveloperContent.vue'
import './developer.css'

type AgentRun = components['schemas']['AgentRunView']
const developer = useDeveloper()
const runs = ref<AgentRun[]>([])
let timer: ReturnType<typeof setTimeout> | undefined,
  stopSelect: (() => void) | undefined,
  disposed = false

/**
 * This window has no workbench or run stream of its own; it polls the project and home snapshots
 * and marks home runs so their event requests are routed to the home runtime.
 */
async function poll() {
  try {
    const project = unwrap(await api().GET('/api/v1/agent/snapshot')).runs
    const known = new Set(project.map((run) => run.id))
    let home: AgentRun[] = []
    try {
      home = unwrap(
        await api().GET('/api/v1/agent/snapshot', { headers: { [SCOPE_HEADER]: 'home' } }),
      ).runs.filter((run) => !known.has(run.id))
    } catch {
      /* Home runtime unavailable; project runs are still listed. */
    }
    homeScope.runs.clear()
    for (const run of home) homeScope.runs.add(run.id)
    runs.value = [...project, ...home]
  } catch {
    /* Backend restarting; keep the last list and retry. */
  }
  if (!disposed) timer = setTimeout(() => void poll(), 3000)
}
onMounted(async () => {
  try {
    const settings = unwrap(await api().GET('/api/v1/settings'))
    const theme = settings.theme === 'dark' ? 'dark' : 'light'
    document.documentElement.dataset.theme = theme
    document.documentElement.classList.toggle('dark', theme === 'dark')
  } catch {
    /* Keep the light default. */
  }
  stopSelect = window.yzpt?.dev?.onSelect((selection) => developer.select(selection))
  const pending = await window.yzpt?.dev?.takeSelection()
  if (pending) developer.select(pending)
  await poll()
})
onUnmounted(() => {
  disposed = true
  clearTimeout(timer)
  stopSelect?.()
})
</script>
<template>
  <main class="dev-window" data-testid="developer-window">
    <DeveloperContent :active="true" :runs="runs" />
  </main>
</template>
