import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { useSettingsDialog, type SettingsTab } from '../stores/settings'
import { usePhenotypeView } from '../phenotyping/state'

export type PanelTab =
  'artifacts' | 'progress' | 'files' | 'subagents' | 'map' | 'preview' | 'projects'
/** Shared Classic documents hosted inside the Agentic panel's workbench view. */
export type DockDocument = 'map' | 'overview' | 'tasks' | 'phenotyping'
export type PreviewTarget =
  | { kind: 'artifact'; id: string }
  | { kind: 'attachment'; id: string }
  | { kind: 'task'; runId: string; id: string }

const KEY = 'yzpt.agentic.layout.v1'
interface Saved {
  sidebar: number
  panel: number
  sidebarCollapsed: boolean
  panelOpen: boolean
  tab: PanelTab
}
function load(): Saved {
  const fallback: Saved = {
    sidebar: 256,
    panel: 440,
    sidebarCollapsed: false,
    panelOpen: true,
    tab: 'progress',
  }
  try {
    return { ...fallback, ...JSON.parse(localStorage.getItem(KEY) || '{}') }
  } catch {
    return fallback
  }
}

/** View state of the Agentic workspace; persisted per viewer, never business data. */
export const useAgentic = defineStore('agentic-workspace', () => {
  const saved = load()
  const sidebarWidth = ref(saved.sidebar),
    panelWidth = ref(saved.panel),
    sidebarCollapsed = ref(saved.sidebarCollapsed),
    panelOpen = ref(saved.panelOpen),
    panelMaximized = ref(false),
    tab = ref<PanelTab>(saved.tab),
    preview = ref<PreviewTarget | null>(null),
    selectedTask = ref<{ runId: string; id: string } | null>(null),
    document = ref<DockDocument>('map')
  watch([sidebarWidth, panelWidth, sidebarCollapsed, panelOpen, tab], () => {
    try {
      localStorage.setItem(
        KEY,
        JSON.stringify({
          sidebar: sidebarWidth.value,
          panel: panelWidth.value,
          sidebarCollapsed: sidebarCollapsed.value,
          panelOpen: panelOpen.value,
          tab: tab.value === 'preview' || tab.value === 'projects' ? 'progress' : tab.value,
        }),
      )
    } catch {
      // Layout preference only.
    }
  })
  function show(next: PanelTab) {
    tab.value = next
    panelOpen.value = true
    useWorkbenchMode().libraryOpen = false
  }
  /** Shows a shared workbench document in the panel without leaving Agentic mode. */
  function showDocument(next: DockDocument) {
    document.value = next
    show('map')
    requestAnimationFrame(() => useWorkbench().openDocument(next))
  }
  function togglePanel() {
    panelOpen.value = !panelOpen.value
    if (!panelOpen.value) panelMaximized.value = false
  }
  function openPreview(target: PreviewTarget) {
    preview.value = target
    show('preview')
  }
  function openTask(runId: string, id: string) {
    selectedTask.value = { runId, id }
    show('progress')
  }
  /** Context-aware routing of entity links from answers, references and A2UI surfaces. */
  function openEntity(type: string, id: string) {
    const workbench = useWorkbench()
    if (type === 'artifact' || type === 'attachment') return openPreview({ kind: type, id })
    if (type === 'project') return void workbench.perform(() => workbench.openRecentWorkspace(id))
    if (type === 'experiment')
      return void workbench.perform(async () => {
        await workbench.refreshHierarchy()
        if (await workbench.selectExperiment(id)) showDocument('overview')
      })
    if (type === 'observation')
      return void workbench.perform(async () => {
        if (await workbench.switchObservation(id)) showDocument('map')
      })
    if (type === 'dataset' || type === 'plot' || type === 'field') return showDocument('map')
    if (type === 'job') return showDocument('tasks')
    if (type === 'pointcloud_result' || type === 'raster_regression') {
      usePhenotypeView().show(type === 'pointcloud_result' ? 'pointcloud' : 'rasterRegression', id)
      return showDocument('phenotyping')
    }
    if (type === 'analysis' || type === 'measurement' || type === 'report') {
      usePhenotypeView().show(
        type === 'measurement' ? 'results' : 'analysis',
        type === 'analysis' ? id : '',
      )
      return showDocument('phenotyping')
    }
  }
  function openSettings(next: SettingsTab = 'model') {
    useSettingsDialog().show(next)
  }
  return {
    sidebarWidth,
    panelWidth,
    sidebarCollapsed,
    panelOpen,
    panelMaximized,
    tab,
    preview,
    selectedTask,
    document,
    show,
    showDocument,
    togglePanel,
    openPreview,
    openTask,
    openEntity,
    openSettings,
  }
})
