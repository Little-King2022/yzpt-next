<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  DockviewVue,
  themeLight,
  themeDark,
  type DockviewApi,
  type DockviewReadyEvent,
} from 'dockview-vue'
import TitleBar from './shell/TitleBar.vue'
import StatusBar from './shell/StatusBar.vue'
import StartPage from './shell/StartPage.vue'
import Splitter from './shell/Splitter.vue'
import Ribbon from './ribbon/Ribbon.vue'
import ExplorerPanel from './explorer/ExplorerPanel.vue'
import InspectorPanel from './inspector/InspectorPanel.vue'
import OverviewDocument from './documents/OverviewDocument.vue'
import TaskCenter from './documents/TaskCenter.vue'
import MapView from './map/MapView.vue'
import DataGrid from './documents/DataGrid.vue'
import Dialogs from './dialogs/Dialogs.vue'
import ContextMenu from './shell/ContextMenu.vue'
import { useWorkbench, type DocumentType } from './stores/workbench'
import { t, type TextKey } from './app/i18n'
import { api, unwrap } from './api/client'

const LAYOUT_VERSION = 2
const store = useWorkbench(),
  initializing = ref(true)
let dock: DockviewApi | undefined,
  saveTimer: ReturnType<typeof setTimeout>,
  unsubscribe: (() => void) | undefined
const dockTheme = computed(() => (store.theme === 'dark' ? themeDark : themeLight))
const titles: Record<DocumentType, TextKey> = {
  overview: 'overview',
  map: 'map',
  attributes: 'attributes',
  tasks: 'tasks',
  catalog: 'catalog',
  table: 'table',
}
const components: Record<DocumentType, string> = {
  overview: 'overview',
  map: 'map',
  attributes: 'grid',
  tasks: 'tasks',
  catalog: 'grid',
  table: 'grid',
}
function addDocument(type: DocumentType) {
  if (!dock) return
  const existing = dock.getPanel(type)
  if (existing) {
    existing.api.setActive()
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
}
function saveLayout() {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    if (dock && store.connected && store.workspace.path)
      void store.perform(async () => {
        unwrap(
          await api().PUT('/api/v1/settings', {
            body: { layout: { version: LAYOUT_VERSION, dock: dock!.toJSON() } },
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
  dock = event.api
  store.openDocument = addDocument
  store.resetLayout = defaultLayout
  let restored = false
  const saved = store.layout as { version?: number; dock?: unknown } | null
  if (saved?.version === LAYOUT_VERSION && saved.dock) {
    try {
      dock.fromJSON(saved.dock as Parameters<DockviewApi['fromJSON']>[0])
      restored = !!dock.getPanel('map')
    } catch {
      restored = false
    }
  }
  if (!restored) defaultLayout()
  dock.onDidLayoutChange(saveLayout)
}
watch(
  () => store.theme,
  (theme) => {
    document.documentElement.dataset.theme = theme
    document.documentElement.classList.toggle('dark', theme === 'dark')
  },
  { immediate: true },
)
watch(
  () => store.workspace.path,
  (path) => {
    if (!path) dock = undefined
  },
)
onMounted(async () => {
  await store.perform(store.initialize)
  initializing.value = false
  unsubscribe = window.yzpt?.app.onBackendChange((ready) => {
    store.connected = ready
    if (ready) void store.perform(store.initialize)
  })
})
onUnmounted(() => {
  store.dispose()
  unsubscribe?.()
  clearTimeout(saveTimer)
})
</script>
<template>
  <el-config-provider
    size="small"
    :message="{ max: 3, grouping: true, placement: 'bottom', offset: 44 }"
  >
    <main class="app-shell">
      <TitleBar />
      <div v-if="initializing" class="startup"><span class="spinner" /></div>
      <template v-else-if="store.workspace.path">
        <Ribbon />
        <div class="workbench">
          <aside
            v-if="store.panels.explorer"
            class="sidebar"
            :style="{ width: `${store.panels.explorerWidth}px` }"
          >
            <ExplorerPanel />
          </aside>
          <Splitter v-if="store.panels.explorer" side="left" />
          <section class="document-area">
            <DockviewVue class="dock" :theme="dockTheme" @ready="ready"
              ><template #panel-overview><OverviewDocument /></template
              ><template #panel-map><MapView /></template
              ><template #panel-tasks><TaskCenter /></template
              ><template #panel-grid="{ params }"><DataGrid :type="params.type" /></template
            ></DockviewVue>
          </section>
          <Splitter v-if="store.panels.inspector" side="right" />
          <aside
            v-if="store.panels.inspector"
            class="sidebar inspector"
            :style="{ width: `${store.panels.inspectorWidth}px` }"
          >
            <InspectorPanel />
          </aside>
        </div>
      </template>
      <StartPage v-else />
      <StatusBar />
      <Dialogs />
      <ContextMenu />
    </main>
  </el-config-provider>
</template>
