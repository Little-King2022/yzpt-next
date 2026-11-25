<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import { showErrorToast } from '../ui/errorToast'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useDeveloper, type DeveloperTab } from '../stores/developer'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AgenticLog from './AgenticLog.vue'
import LogViewer from './LogViewer.vue'

const props = defineProps<{
  /** Whether the content is on screen (dialog open, or the developer window). */
  active: boolean
  runs?: components['schemas']['AgentRunView'][]
}>()
const developer = useDeveloper()
const tabs: { id: DeveloperTab; label: TextKey; icon: string }[] = [
  { id: 'agentic', label: 'devAgenticLog', icon: 'sparkle' },
  { id: 'backend', label: 'devBackendLog', icon: 'code' },
  { id: 'main', label: 'devMainLog', icon: 'document' },
  { id: 'environment', label: 'runtimeEnvironment', icon: 'info' },
]
const info = ref<DeveloperInfo | null>(null),
  project = ref<string | null>(null),
  connected = ref(false)
const environment = computed(() => {
  const value = info.value
  if (!value) return []
  return [
    ['App', value.app],
    ['Electron', value.electron],
    ['Chromium', value.chrome],
    ['Node.js', value.node],
    ['Platform', value.platform],
    ['Packaged', String(value.packaged)],
    ['Backend', value.backendUrl || '—'],
    ['Backend PID', String(value.backendPid ?? '—')],
    ['Connected', String(connected.value)],
    ['Project', project.value || '—'],
    ['User data', value.userData],
    ['Main log', value.mainLog],
    ['Backend logs', value.backendLogs],
  ]
})
watch(
  () => props.active && developer.tab === 'environment',
  async (visible) => {
    if (!visible) return
    info.value = (await window.yzpt?.dev?.info()) ?? null
    try {
      project.value = unwrap(await api().GET('/api/v1/workspace')).path || null
      connected.value = true
    } catch {
      connected.value = false
    }
  },
  { immediate: true },
)
const loadBackend = async (limit: number) =>
  unwrap(await api().GET('/api/v1/logs', { params: { query: { limit } } }))
const loadMain = async (limit: number) =>
  (await window.yzpt?.dev?.mainLog(limit)) ?? { lines: [], file: '' }
const openLogs = (which: 'main' | 'backend') => async () => {
  try {
    await window.yzpt?.dev?.openLogs(which)
  } catch (error) {
    showErrorToast(error instanceof Error ? error.message : String(error))
  }
}
const openBackendLogs = openLogs('backend'),
  openMainLogs = openLogs('main')
const reload = () => window.location.reload()
function select(value: string | number) {
  developer.tab = value as DeveloperTab
}
</script>
<template>
  <TabsRoot class="dev-shell" :model-value="developer.tab" @update:model-value="select">
    <header class="dev-head">
      <slot name="title" />
      <TabsList class="dev-tabs" :aria-label="t('developer')">
        <TabsTrigger v-for="tab in tabs" :key="tab.id" :value="tab.id" class="dev-tab">
          <Icon :name="tab.icon" :size="14" />{{ t(tab.label) }}
        </TabsTrigger>
      </TabsList>
      <span class="dev-head-actions">
        <button class="button small" data-testid="dev-tools" @click="developer.devTools()">
          <Icon name="window_dev_tools" :size="14" />DevTools<kbd>F12</kbd>
        </button>
        <button
          class="icon-button"
          :title="t('devReload')"
          :aria-label="t('devReload')"
          @click="reload"
        >
          <Icon name="arrow_clockwise" :size="16" />
        </button>
        <slot name="actions" />
      </span>
    </header>
    <TabsContent value="agentic" class="dev-page"><AgenticLog :source="runs" /></TabsContent>
    <TabsContent value="backend" class="dev-page">
      <LogViewer :load="loadBackend" :open-folder="openBackendLogs" />
    </TabsContent>
    <TabsContent value="main" class="dev-page">
      <LogViewer :load="loadMain" :open-folder="openMainLogs" />
    </TabsContent>
    <TabsContent value="environment" class="dev-page">
      <table class="data-table compact dev-env">
        <tbody>
          <tr v-for="[key, value] in environment" :key="key">
            <th>{{ key }}</th>
            <td class="mono">{{ value }}</td>
          </tr>
        </tbody>
      </table>
    </TabsContent>
  </TabsRoot>
</template>
