<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onUnmounted, ref, watch } from 'vue'
import {
  DockviewVue,
  themeLight,
  themeDark,
  type DockviewApi,
  type DockviewReadyEvent,
} from 'dockview-vue'
import Splitter from '../shell/Splitter.vue'
import ExplorerPanel from '../explorer/ExplorerPanel.vue'
import BotDockMenu from '../bot/BotDockMenu.vue'
import InspectorPanel from '../inspector/InspectorPanel.vue'
import OverviewDocument from '../documents/OverviewDocument.vue'
import TaskCenter from '../documents/TaskCenter.vue'
import MapView from '../map/MapView.vue'
import { useWorkbench, type DocumentType } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import { api, unwrap } from '../api/client'
import { useWorkbenchMode } from '../stores/mode'
import 'dockview-vue/dist/styles/dockview.css'
import 'ol/ol.css'

const documentLoaders = {
  grid: () => import('../documents/DataGrid.vue'),
  phenotyping: () => import('../phenotyping/PhenotypeDocument.vue'),
  modelops: () => import('../modelops/ModelOpsDocument.vue'),
}
const DataGrid = defineAsyncComponent(documentLoaders.grid)
const PhenotypeDocument = defineAsyncComponent(documentLoaders.phenotyping)
const ModelOpsDocument = defineAsyncComponent(documentLoaders.modelops)
defineProps<{ compact: boolean }>()
const host = ref<HTMLElement>()
const mapView = ref<InstanceType<typeof MapView>>()
const attributesVisible = ref(false)
const attributesGrid = ref<{ finishEditing: () => void }>()
const LAYOUT_VERSION = 3
const store = useWorkbench(),
  mode = useWorkbenchMode()
type SavedDock = Parameters<DockviewApi['fromJSON']>[0]
// Persisted layout keys predate the Agentic rename; `agent` stays the stored key.
type LayoutKey = 'agent' | 'classic'
const layoutKey = (value: string): LayoutKey => (value === 'classic' ? 'classic' : 'agent')
const layouts: Partial<Record<LayoutKey, SavedDock>> = {}
type DockPanel = NonNullable<ReturnType<DockviewApi['getPanel']>>
const visibilityListeners = new Map<string, { panel: DockPanel; dispose: () => void }>()
const dockListeners: { dispose: () => void }[] = []
let restoring = false
let dock: DockviewApi | undefined,
  saveTimer: ReturnType<typeof setTimeout>,
  resizeObserver: ResizeObserver | undefined,
  releaseDocumentHost: (() => void) | undefined
const dockTheme = computed(() => (store.theme === 'dark' ? themeDark : themeLight))
const titles: Record<DocumentType, TextKey> = {
  overview: 'overview',
  map: 'map',
  attributes: 'attributes',
  tasks: 'tasks',
  catalog: 'catalog',
  table: 'table',
  phenotyping: 'phenotyping',
  modelops: 'modelWorkshop',
}
const components: Record<DocumentType, string> = {
  overview: 'overview',
  map: 'map',
  attributes: 'grid',
  tasks: 'tasks',
  catalog: 'grid',
  table: 'grid',
  phenotyping: 'phenotyping',
  modelops: 'modelops',
}
function bindGrid(instance: unknown, type: string) {
  if (type === 'attributes') attributesGrid.value = instance as typeof attributesGrid.value
}
function syncDocumentVisibility() {
  for (const id of ['map', 'attributes']) {
    const panel = dock?.getPanel(id)
    const listener = visibilityListeners.get(id)
    if (listener?.panel === panel) continue
    listener?.dispose()
    visibilityListeners.delete(id)
    if (panel) {
      const subscription = panel.api.onDidVisibilityChange(syncDocumentVisibility)
      visibilityListeners.set(id, { panel, dispose: () => subscription.dispose() })
    }
  }
  attributesVisible.value = !!dock?.getPanel('attributes')?.api.isVisible
  store.mapDocumentVisible = !!dock?.getPanel('map')?.api.isVisible
  store.activeDocument = (dock?.activePanel?.id as DocumentType) ?? ''
}
function clearDockListeners() {
  for (const listener of dockListeners.splice(0)) listener.dispose()
  for (const listener of visibilityListeners.values()) listener.dispose()
  visibilityListeners.clear()
}
async function collapseAttributes() {
  const panel = dock?.getPanel('attributes')
  if (!panel?.api.isVisible) return
  attributesGrid.value?.finishEditing()
  if (!dock?.getPanel('map')) addDocument('map')
  const group = panel.group
  // A restored layout may share this group with the map or another document.
  const sibling = group.panels.find((item) => item.id === 'map')
    || group.panels.find((item) => item.id !== 'attributes')
  if (sibling) sibling.api.setActive()
  else {
    const map = dock?.getPanel('map')
    map?.group.api.setVisible(true)
    map?.api.setActive()
    // Hiding retains Dockview's cached size and the table's component state.
    group.api.setVisible(false)
  }
  syncDocumentVisibility()
  saveLayout()
  await nextTick()
  mapView.value?.focusAttributesToggle()
}
function toggleAttributes() {
  if (attributesVisible.value) void collapseAttributes()
  else addDocument('attributes')
}
function addDocument(type: DocumentType) {
  if (type === 'table') {
    const dataset = store.activeDataset
    if (store.workspace.path && dataset?.data.kind === 'table')
      store.tableDocument = { id: dataset.id, name: dataset.name, workspace: store.workspace.path }
  }
  if (!dock) return
  const existing = dock.getPanel(type)
  if (existing) {
    existing.group.api.setVisible(true)
    existing.api.setActive()
    syncDocumentVisibility()
    saveLayout()
    return
  }
  const map = dock.getPanel('map') || dock.getPanel('overview')
  dock.addPanel({
    id: type,
    component: components[type],
    title: t(titles[type]),
    params: { type },
    position: map
      ? { referencePanel: map.id, direction: type === 'attributes' ? 'below' : 'within' }
      : undefined,
    ...(type === 'attributes' ? { initialHeight: 260 } : {}),
  })
  syncDocumentVisibility()
}
function saveLayout() {
  if (restoring) return
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    if (dock && store.connected && store.workspace.path)
      void store.perform(async () => {
        const layout = {
          version: LAYOUT_VERSION,
          ...layouts,
          [layoutKey(mode.mode)]: dock!.toJSON(),
        }
        store.layout = layout
        unwrap(
          await api().PUT('/api/v1/settings', {
            body: { layout },
          }),
        )
      })
  }, 800)
}
function defaultLayout() {
  if (!dock) return
  dock.clear()
  dock.addPanel({ id: 'overview', component: 'overview', title: t('overview') })
  dock.addPanel({
    id: 'map',
    component: 'map',
    title: t('map'),
    position: { referencePanel: 'overview', direction: 'within' },
  })
  dock.getPanel(store.observationId ? 'map' : 'overview')?.api.setActive()
}
function ready(event: DockviewReadyEvent) {
  releaseDocumentHost?.()
  clearDockListeners()
  dock = event.api
  store.resetLayout = defaultLayout
  let restored = false
  const saved = store.layout as {
    version?: number
    dock?: SavedDock
    classic?: SavedDock
    agent?: SavedDock
  } | null
  if (saved?.version === 2 && saved.dock) layouts.classic = saved.dock
  if (saved?.version === LAYOUT_VERSION)
    Object.assign(layouts, { classic: saved.classic, agent: saved.agent })
  const current = layouts[layoutKey(mode.mode)] || layouts.classic
  if (current) {
    try {
      dock.fromJSON(current)
      restored = !!dock.getPanel('map')
    } catch {
      restored = false
    }
  }
  if (!restored) defaultLayout()
  syncDocumentVisibility()
  dockListeners.push(
    dock.onDidActivePanelChange(syncDocumentVisibility),
    dock.onDidAddPanel(syncDocumentVisibility),
    dock.onDidRemovePanel(syncDocumentVisibility),
    dock.onDidLayoutFromJSON(syncDocumentVisibility),
    dock.onDidLayoutChange(() => {
      syncDocumentVisibility()
      saveLayout()
    }),
  )
  resizeObserver = new ResizeObserver(() => {
    if (host.value) dock?.layout(host.value.clientWidth, host.value.clientHeight)
  })
  if (host.value) resizeObserver.observe(host.value)
  // A navigation click can arrive while the document host is still loading.
  // Replay it after restoring the layout so the default tab cannot replace it.
  releaseDocumentHost = store.registerDocumentHost(addDocument)
}
async function prepareVisibleFrame(signal: AbortSignal) {
  if (!host.value?.clientWidth || !host.value.clientHeight) return
  const visible = (dock?.panels ?? []).filter((panel) => panel.api.isVisible)
  await Promise.allSettled(visible.map(({ api }) =>
    documentLoaders[api.component as keyof typeof documentLoaders]?.(),
  ))
  if (!signal.aborted) await mapView.value?.prepareVisibleFrame(signal)
}
defineExpose({ prepareVisibleFrame })
watch(
  () => mode.mode,
  (nextMode, previousMode) => {
    if (!dock) return
    const next = layoutKey(nextMode),
      previous = layoutKey(previousMode)
    clearTimeout(saveTimer)
    layouts[previous] = dock.toJSON()
    if (layouts[next]) {
      restoring = true
      try {
        dock.fromJSON(layouts[next], { reuseExistingPanels: true })
      } finally {
        restoring = false
      }
    }
    layouts[next] = dock.toJSON()
    syncDocumentVisibility()
    saveLayout()
  },
)
onUnmounted(() => {
  releaseDocumentHost?.()
  clearDockListeners()
  store.mapDocumentVisible = false
  clearTimeout(saveTimer)
  resizeObserver?.disconnect()
})
</script>
<template>
  <div class="workbench">
    <aside
      v-show="!compact && store.panels.explorer"
      class="sidebar"
      :style="{ width: `${store.panels.explorerWidth}px` }"
    >
      <ExplorerPanel />
      <BotDockMenu v-if="store.appearance.showPet && !compact && store.panels.explorer" />
    </aside>
    <Splitter v-show="!compact && store.panels.explorer" side="left" />
    <section ref="host" class="document-area">
      <DockviewVue class="dock" :theme="dockTheme" @ready="ready"
        ><template #panel-overview><OverviewDocument /></template
        ><template #panel-map><MapView ref="mapView" :attributes-toggle="compact" :attributes-visible="attributesVisible" @toggle-attributes="toggleAttributes" /></template><template #panel-tasks><TaskCenter /></template
        ><template #panel-grid="{ params }"><DataGrid :ref="(instance) => bindGrid(instance, params.type)" :type="params.type" :collapsible="compact && params.type === 'attributes'" @collapse="collapseAttributes" /></template
        ><template #panel-phenotyping><PhenotypeDocument /></template
        ><template #panel-modelops><ModelOpsDocument /></template
      ></DockviewVue>
    </section>
    <Splitter v-show="!compact && store.inspectorVisible" side="right" />
    <aside
      v-show="!compact && store.inspectorVisible"
      class="sidebar inspector"
      :style="{ width: `${store.panels.inspectorWidth}px` }"
    >
      <InspectorPanel />
    </aside>
  </div>
</template>
