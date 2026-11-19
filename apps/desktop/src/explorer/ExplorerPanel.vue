<script setup lang="ts">
import { matchesShortcut } from '../app/shortcuts'
import { confirmAction } from '../app/confirm'
import { computed, nextTick, ref } from 'vue'
import { useWorkbench, dataValue, type RecordView } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { t } from '../app/i18n'
import { shortDate } from '../app/time'
import Icon from '../app/Icon.vue'
import { showContextMenu, commandEntry } from '../app/contextMenu'
import { acceptPending } from '../app/pending'
import { fitPlots } from '../app/plotActions'
import { revealDataset } from '../app/datasetActions'
import { bandPresets } from '../map/raster'

const store = useWorkbench(),
  commands = useCommands()
const collapsed = ref<Record<string, boolean>>({})
const renaming = ref(''),
  renameValue = ref(''),
  renameInput = ref<HTMLInputElement[]>()
const observationsOf = (experimentId: string) =>
  store.observations
    .filter((item) => item.parent_id === experimentId)
    .sort((a, b) =>
      String(dataValue(a, 'observed_at')).localeCompare(String(dataValue(b, 'observed_at'))),
    )
const importing = computed(() =>
  store.running.filter(
    (job) => job.type === 'import' && job.params.observation_id === store.observationId,
  ),
)
const rasters = computed(() => store.datasets.filter((item) => item.data.kind === 'raster'))
const others = computed(() =>
  store.datasets.filter((item) => item.data.kind !== 'raster' && item.data.kind !== 'plot_crop'),
)
const plotCrops = computed(() => store.datasets.filter((item) => item.data.kind === 'plot_crop'))
const cropCount = (record: RecordView) =>
  record.data.meta?.count || (record.data.meta?.items as unknown[] | undefined)?.length || 0
function expanded(id: string) {
  return !collapsed.value[id]
}
function toggle(id: string) {
  collapsed.value = { ...collapsed.value, [id]: expanded(id) }
}
async function newObservation(experiment: RecordView) {
  if (store.experimentId !== experiment.id) await store.selectExperiment(experiment.id)
  if (store.experimentId === experiment.id) store.dialog = 'observation'
}
function selectLayer(record: RecordView) {
  store.datasetId = record.id
  store.selectedIds = []
  store.inspectorFocus = 'layer'
  if (record.data.kind === 'table') store.openDocument('table')
  if (record.data.kind === 'plot_crop' && !store.panels.inspector) store.togglePanel('inspector')
}
async function move(record: RecordView, delta: number) {
  const items = store.datasets.slice(),
    index = items.findIndex((item) => item.id === record.id),
    target = index + delta
  if (target < 0 || target >= items.length) return
  items.splice(target, 0, items.splice(index, 1)[0])
  for (const [position, item] of items.entries())
    await store.updateDataset(item, { style: { order: items.length - position } })
}
async function startRename(record: RecordView) {
  renaming.value = record.id
  renameValue.value = record.name
  await nextTick()
  renameInput.value?.[0]?.select()
}
async function finishRename(record: RecordView) {
  const name = renameValue.value.trim()
  renaming.value = ''
  if (name && name !== record.name) await store.updateDataset(record, { name })
}
async function removeLayer(record: RecordView) {
  try {
    await confirmAction(record.name, `${t('remove')}「${record.name}」`, {
      type: 'warning',
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
      confirmButtonClass: 'el-button--danger',
    })
  } catch {
    return
  }
  const { api, unwrap } = await import('../api/client')
  unwrap(
    await api().DELETE('/api/v1/datasets/{identifier}', {
      params: { path: { identifier: record.id } },
    }),
  )
  if (store.datasetId === record.id) store.datasetId = ''
  await store.refreshData()
  await store.refreshStats()
}
function setVisible(record: RecordView, visible: boolean) {
  return store.updateDataset(record, { style: { visible } })
}
function zoomTo(record: RecordView) {
  selectLayer(record)
  store.openDocument('map')
  store.mapAction('extent')
}
function layerMenu(event: MouseEvent, record: RecordView) {
  const raster = record.data.kind === 'raster',
    visible = record.data.style?.visible !== false,
    presets = bandPresets(record),
    index = store.datasets.findIndex((item) => item.id === record.id)
  showContextMenu(
    event,
    [
      raster && { label: t('zoomToLayer'), icon: 'zoom_fit', run: () => zoomTo(record) },
      {
        label: t('layerProperties'),
        icon: 'paint_brush',
        run: () => {
          selectLayer(record)
          if (!store.panels.inspector) store.togglePanel('inspector')
        },
      },
      {
        label: t('openFolder'),
        icon: 'folder_open',
        run: () => store.perform(() => revealDataset(record.id)),
      },
      raster && {
        label: visible ? t('hide') : t('show'),
        icon: visible ? 'eye_off' : 'eye',
        run: () => setVisible(record, !visible),
      },
      raster &&
        !!presets.trueColor && {
          label: t('trueColor'),
          icon: 'image',
          divided: true,
          run: () =>
            store.updateDataset(record, { style: { bands: presets.trueColor, colormap: '' } }),
        },
      raster &&
        !!presets.falseColor && {
          label: t('falseColor'),
          icon: 'leaf_two',
          run: () =>
            store.updateDataset(record, { style: { bands: presets.falseColor, colormap: '' } }),
        },
      { label: t('moveUp'), divided: true, disabled: index <= 0, run: () => move(record, -1) },
      {
        label: t('moveDown'),
        disabled: index < 0 || index >= store.datasets.length - 1,
        run: () => move(record, 1),
      },
      { label: t('rename'), icon: 'rename', shortcut: 'F2', run: () => startRename(record) },
      {
        label: t('remove'),
        icon: 'delete',
        danger: true,
        divided: true,
        run: () => removeLayer(record),
      },
    ],
    record.name,
  )
}
function plotLayerMenu(event: MouseEvent) {
  const empty = !store.collection.features.length
  showContextMenu(
    event,
    [
      commandEntry('view.attributes'),
      { label: t('zoomToPlots'), icon: 'zoom_fit', disabled: empty, run: () => fitPlots('all') },
      {
        label: t('layerProperties'),
        icon: 'paint_brush',
        run: () => {
          store.selectedIds = []
          store.inspectorFocus = 'plotLayer'
          if (!store.panels.inspector) store.togglePanel('inspector')
        },
      },
      {
        label: store.overlays.plots ? t('hide') : t('show'),
        icon: store.overlays.plots ? 'eye_off' : 'eye',
        run: () => {
          store.overlays.plots = !store.overlays.plots
        },
      },
      commandEntry('plot.save', { divided: true }),
      commandEntry('plot.export'),
      commandEntry('plot.fields'),
    ],
    t('plot'),
  )
}
function pendingMenu(event: MouseEvent) {
  showContextMenu(
    event,
    [
      {
        label: t('preview'),
        icon: 'sparkle',
        run: () => {
          store.selectedIds = []
          store.inspectorFocus = 'auto'
          if (!store.panels.inspector) store.togglePanel('inspector')
        },
      },
      {
        label: store.overlays.pending ? t('hide') : t('show'),
        icon: store.overlays.pending ? 'eye_off' : 'eye',
        run: () => {
          store.overlays.pending = !store.overlays.pending
        },
      },
      { label: t('accept'), icon: 'checkmark', divided: true, run: acceptPending },
      {
        label: t('discard'),
        icon: 'dismiss',
        danger: true,
        run: () => {
          store.pending = null
        },
      },
    ],
    t('candidates'),
  )
}
interface RowKeys {
  open?: () => unknown
  rename?: () => unknown
  remove?: () => unknown
  menu?: (event: MouseEvent) => unknown
  expand?: (open: boolean) => unknown
  toggle?: () => unknown
}
/** Shared tree keyboard: Enter open, F2 rename, Delete remove, menu key, arrows move/expand. */
function rowKeys(event: KeyboardEvent, keys: RowKeys) {
  if (event.target !== event.currentTarget) return
  const row = event.currentTarget as HTMLElement
  const run = (action?: () => unknown) => {
    if (!action) return
    event.preventDefault()
    void store.perform(async () => action())
  }
  if (event.key === 'Enter') run(keys.open)
  else if (event.key === 'F2') run(keys.rename)
  else if (matchesShortcut(event, 'Delete')) run(keys.remove)
  else if (event.key === ' ') run(keys.toggle)
  else if (event.key === 'ArrowRight' && keys.expand) run(() => keys.expand!(true))
  else if (event.key === 'ArrowLeft' && keys.expand) run(() => keys.expand!(false))
  else if (keys.menu && (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10'))) {
    event.preventDefault()
    const rect = row.getBoundingClientRect()
    keys.menu(new MouseEvent('contextmenu', { clientX: rect.left + 28, clientY: rect.bottom }))
  } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
    const scope = row.closest('.tree, .layer-list') ?? row.parentElement!
    const rows = [...scope.querySelectorAll<HTMLElement>('[data-row]')]
    const index = rows.indexOf(row)
    const next =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? rows.length - 1
          : index + (event.key === 'ArrowDown' ? 1 : -1)
    if (rows[next]) {
      event.preventDefault()
      rows[next].focus()
    }
  }
}
function observationMenu(event: MouseEvent, record: RecordView) {
  showContextMenu(
    event,
    [
      {
        label: t('open'),
        icon: 'open',
        shortcut: 'Enter',
        run: () => store.openObservation(record.id),
      },
      {
        label: t('importRaster'),
        icon: 'image_add',
        run: async () => {
          if (store.observationId !== record.id) await store.openObservation(record.id)
          if (store.observationId === record.id) await store.importData('raster')
        },
      },
      {
        label: t('deleteObservation'),
        icon: 'delete',
        shortcut: 'Delete',
        danger: true,
        divided: true,
        run: () => store.confirmDelete('observation', record),
      },
    ],
    record.name,
  )
}
function experimentMenu(event: MouseEvent, record: RecordView) {
  showContextMenu(
    event,
    [
      { label: t('overview'), icon: 'board', run: () => store.selectExperiment(record.id) },
      { label: t('newObservation'), icon: 'camera_add', run: () => newObservation(record) },
      {
        label: t('deleteExperiment'),
        icon: 'delete',
        shortcut: 'Delete',
        danger: true,
        divided: true,
        run: () => store.confirmDelete('experiment', record),
      },
    ],
    record.name,
  )
}
</script>
<template>
  <div class="explorer" data-own-keys>
    <header class="pane-header">
      <span>{{ t('experiments') }}</span>
      <button
        class="icon-button"
        :title="t('newExperiment')"
        :aria-label="t('newExperiment')"
        @click="commands.execute('experiment.new')"
      >
        <Icon name="add" :size="16" />
      </button>
    </header>
    <div class="tree" role="tree">
      <div v-if="!store.experiments.length" class="pane-empty">
        <Icon name="beaker" :size="28" />
        <span>{{ t('emptyExperiments') }}</span>
        <button class="button primary" @click="commands.execute('experiment.new')">
          {{ t('newExperiment') }}
        </button>
      </div>
      <div v-for="experiment in store.experiments" :key="experiment.id" role="treeitem">
        <div
          class="tree-row experiment-row"
          :class="{ active: store.experimentId === experiment.id && !store.observationId }"
          tabindex="0"
          data-row
          @click="store.perform(() => store.selectExperiment(experiment.id))"
          @contextmenu="experimentMenu($event, experiment)"
          @keydown="
            rowKeys($event, {
              open: () => store.selectExperiment(experiment.id),
              remove: () => store.confirmDelete('experiment', experiment),
              menu: (menu) => experimentMenu(menu, experiment),
              expand: (open) => open !== expanded(experiment.id) && toggle(experiment.id),
            })
          "
        >
          <button
            class="tree-toggle"
            :aria-label="experiment.name"
            @click.stop="toggle(experiment.id)"
          >
            <Icon :name="expanded(experiment.id) ? 'chevron_down' : 'chevron_right'" :size="12" />
          </button>
          <Icon name="beaker" :size="16" class="tree-icon" />
          <span class="tree-label">{{ experiment.name }}</span>
          <span class="tree-badge">{{ experiment.code }}</span>
          <button
            class="tree-more"
            :aria-label="t('more')"
            @click.stop="experimentMenu($event, experiment)"
          >
            <Icon name="more_horizontal" :size="14" />
          </button>
        </div>
        <template v-if="expanded(experiment.id)">
          <template v-for="observation in observationsOf(experiment.id)" :key="observation.id">
            <div
              class="tree-row observation-row"
              :class="{ active: store.observationId === observation.id }"
              role="treeitem"
              tabindex="0"
              data-row
              @click="store.perform(() => store.openObservation(observation.id))"
              @contextmenu="observationMenu($event, observation)"
              @keydown="
                rowKeys($event, {
                  open: () => store.openObservation(observation.id),
                  remove: () => store.confirmDelete('observation', observation),
                  menu: (menu) => observationMenu(menu, observation),
                })
              "
            >
              <span class="tree-date mono">{{
                shortDate(dataValue(observation, 'observed_at'))
              }}</span>
              <span class="tree-label">{{ observation.name }}</span>
              <span class="tree-status">
                <Icon
                  name="image"
                  :size="12"
                  :class="{ on: (store.stats[observation.id]?.rasters || 0) > 0 }"
                />
                <Icon
                  name="grid_dots"
                  :size="12"
                  :class="{ on: (store.stats[observation.id]?.plots || 0) > 0 }"
                />
              </span>
              <button
                class="tree-more"
                :aria-label="t('more')"
                @click.stop="observationMenu($event, observation)"
              >
                <Icon name="more_horizontal" :size="14" />
              </button>
            </div>
            <template v-if="store.observationId === observation.id">
              <div
                v-for="crop in plotCrops"
                :key="crop.id"
                class="tree-row crop-row"
                :class="{ active: store.datasetId === crop.id }"
                role="treeitem"
                @click="selectLayer(crop)"
                @contextmenu="layerMenu($event, crop)"
              >
                <Icon name="image" :size="14" class="tree-icon" />
                <span class="tree-label" :title="crop.name">{{ crop.name }}</span>
                <span class="tree-badge">{{ cropCount(crop) }}</span>
                <button
                  class="tree-more"
                  :aria-label="t('more')"
                  @click.stop="layerMenu($event, crop)"
                >
                  <Icon name="more_horizontal" :size="14" />
                </button>
              </div>
            </template>
          </template>
          <button
            class="tree-row tree-add"
            @click="store.perform(() => newObservation(experiment))"
          >
            <Icon name="add" :size="12" />{{ t('newObservation') }}
          </button>
        </template>
      </div>
    </div>
    <template v-if="store.observationId">
      <header class="pane-header">
        <span>{{ t('layers') }}</span>
        <button
          class="icon-button"
          :title="t('importRaster')"
          :aria-label="t('importRaster')"
          @click="commands.execute('data.raster')"
        >
          <Icon name="image_add" :size="16" />
        </button>
      </header>
      <div class="layer-list">
        <div v-if="store.pending" class="layer-row pending" @contextmenu="pendingMenu">
          <button
            class="layer-eye"
            :aria-label="t('visible')"
            @click="store.overlays.pending = !store.overlays.pending"
          >
            <Icon :name="store.overlays.pending ? 'eye' : 'eye_off'" :size="14" />
          </button>
          <Icon name="sparkle" :size="16" class="layer-icon" />
          <span class="layer-name">{{ t('candidates') }}</span>
          <span class="tree-badge warning">{{ store.pending.features.length }}</span>
        </div>
        <div
          class="layer-row plot-layer-row"
          :class="{ active: store.selectedIds.length > 0 }"
          @contextmenu="plotLayerMenu"
          @dblclick="store.perform(() => fitPlots('all'))"
        >
          <button
            class="layer-eye"
            :aria-label="t('visible')"
            @click="store.overlays.plots = !store.overlays.plots"
          >
            <Icon :name="store.overlays.plots ? 'eye' : 'eye_off'" :size="14" />
          </button>
          <Icon name="grid_dots" :size="16" class="layer-icon plots" />
          <span class="layer-name">{{ t('plot') }}</span>
          <span v-if="store.dirty" class="dirty-dot" :title="t('unsaved')" />
          <span class="tree-badge">{{ store.collection.features.length }}</span>
        </div>
        <div v-for="job in importing" :key="job.id" class="layer-row importing">
          <span class="spinner small" />
          <span class="layer-name">{{ job.message }}</span>
          <span class="tree-badge">{{ Math.round(job.progress * 100) }}%</span>
        </div>
        <div
          v-for="record in [...rasters, ...others]"
          :key="record.id"
          class="layer-row"
          :class="{ active: store.datasetId === record.id }"
          tabindex="0"
          data-row
          @click="selectLayer(record)"
          @dblclick="zoomTo(record)"
          @contextmenu="layerMenu($event, record)"
          @keydown="
            rowKeys($event, {
              open: () => selectLayer(record),
              rename: () => startRename(record),
              remove: () => removeLayer(record),
              menu: (menu) => layerMenu(menu, record),
              toggle:
                record.data.kind === 'raster'
                  ? () => setVisible(record, record.data.style?.visible === false)
                  : undefined,
            })
          "
        >
          <button
            v-if="record.data.kind === 'raster'"
            class="layer-eye"
            :aria-label="t('visible')"
            @click.stop="
              store.perform(() => setVisible(record, record.data.style?.visible === false))
            "
          >
            <Icon :name="record.data.style?.visible === false ? 'eye_off' : 'eye'" :size="14" />
          </button>
          <span v-else class="layer-eye" />
          <Icon
            :name="
              record.data.kind === 'raster'
                ? 'image'
                : record.data.kind === 'table'
                  ? 'document_table'
                  : 'cube'
            "
            :size="16"
            class="layer-icon"
          />
          <input
            v-if="renaming === record.id"
            ref="renameInput"
            v-model="renameValue"
            class="rename-input"
            :aria-label="t('rename')"
            @click.stop
            @keydown.enter="store.perform(() => finishRename(record))"
            @keydown.escape.stop="renaming = ''"
            @blur="store.perform(() => finishRename(record))"
          />
          <span v-else class="layer-name" :title="record.name">{{ record.name }}</span>
          <button class="tree-more" :aria-label="t('more')" @click.stop="layerMenu($event, record)">
            <Icon name="more_horizontal" :size="14" />
          </button>
        </div>
        <div v-if="!store.datasets.length && !importing.length" class="pane-empty compact">
          <Icon name="image" :size="24" />
          <span>{{ t('emptyRaster') }}</span>
          <button class="button primary" @click="commands.execute('data.raster')">
            {{ t('importRaster') }}
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
