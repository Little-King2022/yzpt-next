import { defineStore } from 'pinia'
import { nextTick, ref, watch } from 'vue'
import { useWorkbench, type DocumentType } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { useSettingsDialog, type SettingsTab } from '../stores/settings'
import { openEntityPage } from '../app/classicNavigation'
import { api, unwrap, type AgentScope } from '../api/client'
import { mt } from '../modelops/zh-CN'

export type PanelTab =
  'artifacts' | 'progress' | 'files' | 'subagents' | 'map' | 'preview' | 'projects' | 'bot'
/** Shared Classic documents hosted inside the Agentic panel's workbench view. */
export type DockDocument = DocumentType
export type PreviewTarget =
  | { kind: 'artifact'; id: string }
  | { kind: 'attachment'; id: string; scope?: AgentScope }
  | { kind: 'web'; runId: string; selected?: number }
  | { kind: 'task'; runId: string; id: string }
  | { kind: 'code-draft'; conversationId: string; path: string }

export interface UnsavedCodeDraft {
  source: string
  base: string
  hash: string
}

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
    sidebar: 232,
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
    workshopContext = ref(false),
    tab = ref<PanelTab>(saved.tab),
    preview = ref<PreviewTarget | null>(null),
    unsavedCodeDrafts = ref(new Map<string, UnsavedCodeDraft>()),
    composerDrafts = ref(new Map<string, string>()),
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
          tab: ['preview', 'projects', 'bot'].includes(tab.value) ? 'progress' : tab.value,
        }),
      )
    } catch {
      // Layout preference only.
    }
  })
  function show(next: PanelTab) {
    tab.value = next
    panelOpen.value = true
    const mode = useWorkbenchMode()
    mode.libraryOpen = false
    if (next === 'projects' || next === 'bot') mode.modelopsOpen = false
    workshopContext.value = mode.modelopsOpen
  }
  /** Shows a shared workbench document in the panel without leaving Agentic mode. */
  function showDocument(next: DockDocument) {
    useWorkbenchMode().modelopsOpen = false
    document.value = next
    show('map')
    void nextTick(() => {
      if (document.value === next && tab.value === 'map') useWorkbench().openDocument(next)
    })
  }
  function togglePanel() {
    panelOpen.value = !panelOpen.value
    if (!panelOpen.value) {
      panelMaximized.value = false
      workshopContext.value = false
    }
  }
  watch(() => useWorkbenchMode().modelopsOpen, () => { workshopContext.value = false })
  function openPreview(target: PreviewTarget) {
    preview.value = target.kind === 'attachment' && !target.scope && useWorkbenchMode().modelopsOpen
      ? { ...target, scope: 'modelops' } : target
    show('preview')
  }
  function openTask(runId: string, id: string) {
    selectedTask.value = { runId, id }
    show('progress')
  }
  /** Context-aware routing of entity links from answers, references and OpenUI surfaces. */
  let studyNavigation = 0
  function openImageStudy(id: string, file?: string) {
    const request = ++studyNavigation
    const workbench = useWorkbench()
    return workbench.perform(async () => {
      const { useModelops } = await import('../stores/modelops')
      const study = unwrap(await api().GET('/api/v1/cv/image-studies/{study_id}', { params: { path: { study_id: id } } }))
      if (request !== studyNavigation) return
      if (file && !study.files?.includes(file)) throw new Error(mt('studyFileUnavailable'))
      const store = useModelops()
      store.selectedStudyId = id
      store.selectedStudyFile = file ?? ''
      store.studyNavigation++
      store.openImageStudies()
      if (useWorkbenchMode().mode === 'agentic') {
        workshopContext.value = false
        useWorkbenchMode().libraryOpen = false
        useWorkbenchMode().modelopsOpen = true
      } else workbench.openDocument('modelops')
    })
  }
  function openEntity(type: string, id: string, workspaceId?: string) {
    const workbench = useWorkbench()
    if (type === 'artifact' || type === 'attachment') return openPreview({ kind: type, id })
    if (type === 'cv_image_study') return void openImageStudy(id)
    if (type === 'cv_task') return void workbench.perform(async () => {
      const { useModelops } = await import('../stores/modelops')
      const store = useModelops()
      store.selectedTaskId = id
      if (useWorkbenchMode().mode === 'agentic') {
        workshopContext.value = false
        useWorkbenchMode().modelopsOpen = true
      }
      else workbench.openDocument('modelops')
      if (store.loaded) await store.select(id)
    })
    if (type === 'project') return void workbench.perform(async () => {
      if (workbench.workspace.project?.id === id) return showDocument('overview')
      // Older cards use an explicitly registered folder path.
      if (/^(?:[A-Za-z]:[\\/]|[\\/]{2}|\/)/.test(id)) return workbench.openRecentWorkspace(id)
      const target = unwrap(await api().GET('/api/v1/navigation/project', {
        params: { query: { identifier: id } },
      }))
      return workbench.openRecentWorkspace(target.path)
    })
    return void workbench.perform(() => openEntityPage(type, id, showDocument, workspaceId))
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
    workshopContext,
    tab,
    preview,
    unsavedCodeDrafts,
    composerDrafts,
    selectedTask,
    document,
    show,
    showDocument,
    togglePanel,
    openPreview,
    openTask,
    openEntity,
    openImageStudy,
    openSettings,
  }
})
