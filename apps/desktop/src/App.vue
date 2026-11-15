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
import GeoJSON from 'ol/format/GeoJSON'
import proj4 from 'proj4'
import { register } from 'ol/proj/proj4'
import Ribbon from './ribbon/Ribbon.vue'
import WorkspacePanel from './features/WorkspacePanel.vue'
import MapView from './map/MapView.vue'
import DataGrid from './features/DataGrid.vue'
import TaskPanel from './features/TaskPanel.vue'
import MetadataPanel from './features/MetadataPanel.vue'
import Dialogs from './features/Dialogs.vue'
import Icon from './app/Icon.vue'
import { useWorkbench, type Collection } from './stores/workbench'
import { useCommands } from './app/commands'
import { t, type TextKey } from './app/i18n'
import { api, unwrap } from './api/client'
import { withoutNullIds } from './map/geojson'

const store = useWorkbench(),
  commands = useCommands(),
  initializing = ref(true)
let dock: DockviewApi | undefined,
  saveTimer: ReturnType<typeof setTimeout>,
  unsubscribe: (() => void) | undefined
const dockTheme = computed(() => (store.theme === 'dark' ? themeDark : themeLight))
function addDocument(type: string) {
  const existing = dock?.getPanel(type)
  if (existing) {
    existing.api.setActive()
    return
  }
  const titles: Record<string, TextKey> = {
    map: 'map',
    attributes: 'attributes',
    tasks: 'tasks',
    experiments: 'experiments',
    observations: 'observations',
    catalog: 'catalog',
    metadata: 'metadata',
    table: 'attributes',
  }
  dock?.addPanel({
    id: type,
    component: ['map', 'tasks', 'metadata'].includes(type) ? type : 'grid',
    title: t(titles[type] || 'data'),
    params: { type },
    position: { referencePanel: 'map', direction: type === 'attributes' ? 'right' : 'within' },
  })
  void saveLayout()
}
async function saveLayout() {
  if (dock && store.connected)
    unwrap(
      await api().PUT('/api/v1/settings', {
        body: { layout: dock.toJSON() as unknown as Record<string, unknown> },
      }),
    )
}
function defaultLayout() {
  if (!dock) return
  dock.clear()
  dock.addPanel({ id: 'map', component: 'map', title: t('map') })
  dock.addPanel({
    id: 'workspace',
    component: 'workspace',
    title: t('workspace'),
    position: { referencePanel: 'map', direction: 'left' },
    initialWidth: 245,
  })
  dock.addPanel({
    id: 'tasks',
    component: 'tasks',
    title: t('tasks'),
    position: { referencePanel: 'map', direction: 'below' },
    initialHeight: 160,
  })
}
function ready(event: DockviewReadyEvent) {
  dock = event.api
  store.openDocument = addDocument
  store.resetLayout = defaultLayout
  let restored = false
  if (store.layout) {
    try {
      dock.fromJSON(store.layout as unknown as Parameters<DockviewApi['fromJSON']>[0])
      restored = true
    } catch {
      /* Reset incompatible layouts. */
    }
  }
  if (!restored) defaultLayout()
  dock.onDidLayoutChange(() => {
    clearTimeout(saveTimer)
    saveTimer = setTimeout(() => {
      if (dock && store.connected)
        void store.perform(async () => {
          unwrap(
            await api().PUT('/api/v1/settings', {
              body: { layout: dock!.toJSON() as unknown as Record<string, unknown> },
            }),
          )
        })
    }, 800)
  })
}
async function acceptPending() {
  if (!store.pending) return
  const crs = store.collection.features.length ? store.collection.crs : store.pending.crs
  await store.ensureField(crs)
  for (const code of [crs, store.pending.crs])
    if (!['EPSG:4326', 'EPSG:3857'].includes(code)) {
      const data = unwrap(await api().GET('/api/v1/crs/{code}', { params: { path: { code } } }))
      proj4.defs(code, data.definition)
      register(proj4)
    }
  const format = new GeoJSON()
  const features = format.readFeatures(withoutNullIds(store.pending), {
    dataProjection: store.pending.crs,
    featureProjection: crs,
  })
  const converted = format.writeFeaturesObject(features) as unknown as Collection
  for (const feature of converted.features) {
    const code = String(feature.properties?.field_code || '')
    if (/^F\d{2}$/.test(code) && !store.fields.some((field) => field.code === code)) {
      const field = unwrap(
        await api().POST('/api/v1/fields', {
          body: { observation_id: store.observationId, code, name: code, crs },
        }),
      )
      store.fields.push(field)
    }
  }
  converted.features.forEach((feature) => {
    delete feature.id
    feature.properties = {
      ...feature.properties,
      field_id:
        store.fields.find((field) => field.code === feature.properties?.field_code)?.id ||
        store.fieldId,
      _key: crypto.randomUUID(),
    }
  })
  store.edited({
    ...store.collection,
    crs,
    features: [...store.collection.features, ...converted.features],
  })
  store.pending = null
}
watch(
  () => store.theme,
  (theme) => {
    document.documentElement.dataset.theme = theme
    document.documentElement.classList.toggle('dark', theme === 'dark')
  },
  { immediate: true },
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
  <el-config-provider size="small"
    ><main class="workbench">
      <header class="titlebar">
        <div class="brand">Y</div>
        <div class="quick-access">
          <button
            v-for="id in ['plot.save', 'plot.undo', 'plot.redo', 'system.theme']"
            :key="id"
            :title="`${t(commands.byId[id].title)} ${commands.byId[id].shortcut || ''}`"
            :aria-label="t(commands.byId[id].title)"
            :disabled="!commands.enabled(commands.byId[id])"
            @click="commands.execute(id)"
          >
            <Icon :name="commands.byId[id].icon" :size="17" />
          </button>
        </div>
        <span class="title"
          >{{ store.workspace.project?.name ? `${store.workspace.project.name} — ` : ''
          }}{{ t('app') }}</span
        ><span class="version">0.1</span>
      </header>
      <Ribbon />
      <div class="context-bar">
        <div class="breadcrumb">
          <Icon name="folder_open" :size="16" /><span>{{
            store.workspace.project?.name || t('emptyProject')
          }}</span
          ><template v-if="store.activeExperiment"
            ><span class="separator">/</span><small>{{ t('experiment') }}</small
            ><span>{{ store.activeExperiment.name }}</span></template
          ><template v-if="store.activeObservation"
            ><span class="separator">/</span><small>{{ t('observation') }}</small
            ><strong>{{ store.activeObservation.name }}</strong></template
          ><template v-if="store.activeDataset"
            ><span class="separator">/</span><small>{{ t('layer') }}</small
            ><span>{{ store.activeDataset.name }}</span></template
          ><span v-if="store.dirty" class="dirty-dot" :title="t('unsaved')">●</span>
        </div>
        <div class="context-actions">
          <el-select
            v-if="store.observationId"
            v-model="store.fieldId"
            :aria-label="t('field')"
            style="width: 130px"
            ><el-option
              v-for="field in store.fields"
              :key="field.id"
              :label="field.name"
              :value="field.id" /></el-select
          ><button
            v-if="store.observationId"
            class="icon-button"
            :aria-label="t('field')"
            :title="t('field')"
            @click="store.dialog = 'field'"
          >
            <Icon name="add" :size="16" /></button
          ><span>{{ store.selectedIds.length }} {{ t('selected') }}</span>
        </div>
      </div>
      <div v-if="store.pending" class="pending-bar">
        <Icon name="wand" :size="18" /><strong>{{ t('pending') }}</strong
        ><span>{{ store.pending.features.length }} {{ t('plot') }}</span
        ><button class="primary" @click="store.perform(acceptPending)">{{ t('accept') }}</button
        ><button @click="store.pending = null">{{ t('discard') }}</button>
      </div>
      <div class="dock-region">
        <DockviewVue
          style="height: 100%; width: 100%"
          v-if="!initializing"
          :theme="dockTheme"
          @ready="ready"
          ><template #panel-map><MapView /></template
          ><template #panel-workspace><WorkspacePanel /></template
          ><template #panel-tasks><TaskPanel /></template
          ><template #panel-grid="{ params }"><DataGrid :type="params.type" /></template
          ><template #panel-metadata><MetadataPanel /></template
        ></DockviewVue>
        <div v-else class="startup"><span class="spinner" /></div>
      </div>
      <footer class="statusbar">
        <span class="status-indicator" :class="{ online: store.connected }" /><span>{{
          store.connected ? t('ready') : t('offline')
        }}</span
        ><span class="status-divider" /><span>{{ store.coordinate }}</span
        ><span>{{ store.scale }}</span
        ><span v-if="store.observationId">{{ store.collection.crs }}</span>
        <div class="status-spacer" />
        <span>{{ store.gpu }}</span
        ><span class="status-divider" /><button @click="store.openDocument('tasks')">
          {{ t('running') }} <b>{{ store.running }}</b>
        </button>
      </footer>
      <Dialogs /></main
  ></el-config-provider>
</template>
