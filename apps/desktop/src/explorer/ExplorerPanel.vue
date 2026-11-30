<script setup lang="ts">
import { matchesShortcut } from '../app/shortcuts'
import { confirmAction } from '../app/confirm'
import { computed, nextTick, ref } from 'vue'
import { useWorkbench, dataValue, PLOT_LAYER, type RecordView } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { t } from '../app/i18n'
import { shortDate } from '../app/time'
import Icon from '../app/Icon.vue'
import { showContextMenu, commandEntry, type MenuEntry } from '../app/contextMenu'
import { acceptPending } from '../app/pending'
import { fitPlots } from '../app/plotActions'
import { revealDataset } from '../app/datasetActions'
import { bandPresets } from '../map/raster'
import { moved, startSort } from '../app/sortable'

const store = useWorkbench(),
  commands = useCommands()
const collapsed = ref<Record<string, boolean>>({})
const renaming = ref(''),
  renameValue = ref(''),
  renameInput = ref<HTMLInputElement[]>()
const observationsByExperiment = computed(
  () => new Map(store.experiments.map((item) => [item.id, store.orderedObservations(item.id)])),
)
const observationsOf = (experimentId: string) =>
  observationsByExperiment.value.get(experimentId) ?? []
type LayerItem = { id: string; plot: true } | { id: string; plot: false; record: RecordView }
/** Layer list rows in stack order; the plot layer sits wherever it was arranged. */
const layerItems = computed<LayerItem[]>(() => {
  const records = new Map(store.listedDatasets.map((item) => [item.id, item]))
  return store.layerStack.flatMap((id): LayerItem[] => {
    if (id === PLOT_LAYER) return [{ id, plot: true }]
    const record = records.get(id)
    return record ? [{ id, plot: false, record }] : []
  })
})
const importing = computed(() =>
  store.running.filter(
    (job) => job.type === 'import' && job.params.observation_id === store.observationId,
  ),
)
const plotCrops = computed(() => store.datasets.filter((item) => item.data.kind === 'plot_crop'))
const cropCount = (record: RecordView) =>
  record.data.meta?.count || (record.data.meta?.items as unknown[] | undefined)?.length || 0
const plotLayerActive = computed(
  () => store.selectedIds.length > 0 || store.inspectorView === 'plotLayer',
)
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

// ---------- Ordering ----------
type Step = -1 | 1 | 'top' | 'bottom'
const experimentIds = () => store.experiments.map((item) => item.id)
const observationIds = (experimentId: string) => observationsOf(experimentId).map((item) => item.id)
function arrangeExperiments(ids: string[] | null) {
  return store.perform(() => store.arrangeExperiments(ids))
}
function arrangeObservations(experimentId: string, ids: string[] | null) {
  return store.perform(() => store.arrangeObservations(experimentId, ids))
}
function arrangeLayers(ids: string[]) {
  return store.perform(() => store.arrangeLayers(ids))
}
function step(ids: string[], id: string, to: Step, apply: (next: string[]) => unknown) {
  const next = moved(ids, id, to)
  return next ? apply(next) : undefined
}
/** Move up/down/top/bottom entries shared by every sortable menu. */
function orderEntries(ids: string[], id: string, apply: (next: string[]) => unknown): MenuEntry[] {
  const index = ids.indexOf(id),
    last = ids.length - 1
  return [
    {
      label: t('moveUp'),
      icon: 'chevron_up',
      shortcut: 'Alt+↑',
      divided: true,
      disabled: index <= 0,
      run: () => step(ids, id, -1, apply),
    },
    {
      label: t('moveDown'),
      icon: 'chevron_down',
      shortcut: 'Alt+↓',
      disabled: index < 0 || index >= last,
      run: () => step(ids, id, 1, apply),
    },
    {
      label: t('moveToTop'),
      icon: 'arrow_upload',
      disabled: index <= 0,
      run: () => step(ids, id, 'top', apply),
    },
    {
      label: t('moveToBottom'),
      icon: 'arrow_download',
      disabled: index < 0 || index >= last,
      run: () => step(ids, id, 'bottom', apply),
    },
  ]
}
const hasCustomOrder = (experimentId: string) =>
  observationsOf(experimentId).some((item) => typeof item.data.position === 'number')

// ---------- Layers ----------
function selectLayer(record: RecordView) {
  store.datasetId = record.id
  store.selectedIds = []
  store.inspectorFocus = 'layer'
  if (record.data.kind === 'table') store.openDocument('table')
  if (record.data.kind === 'plot_crop' && !store.panels.inspector) store.togglePanel('inspector')
}
function selectPlotLayer() {
  store.selectedIds = []
  store.inspectorFocus = 'plotLayer'
  if (!store.panels.inspector) store.togglePanel('inspector')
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
    crop = record.data.kind === 'plot_crop',
    visible = record.data.style?.visible !== false,
    presets = bandPresets(record)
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
      ...(crop ? [] : orderEntries(store.layerStack, record.id, arrangeLayers)),
      {
        label: t('rename'),
        icon: 'rename',
        shortcut: 'F2',
        divided: crop,
        run: () => startRename(record),
      },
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
      { label: t('layerProperties'), icon: 'paint_brush', run: selectPlotLayer },
      {
        label: store.overlays.plots ? t('hide') : t('show'),
        icon: store.overlays.plots ? 'eye_off' : 'eye',
        run: () => {
          store.overlays.plots = !store.overlays.plots
        },
      },
      ...orderEntries(store.layerStack, PLOT_LAYER, arrangeLayers),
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

// ---------- Keyboard ----------
interface RowKeys {
  open?: () => unknown
  rename?: () => unknown
  remove?: () => unknown
  menu?: (event: MouseEvent) => unknown
  expand?: (open: boolean) => unknown
  toggle?: () => unknown
  /** Alt+↑ / Alt+↓ reorder the row within its list. */
  move?: (step: -1 | 1) => unknown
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
  if (event.altKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
    if (!keys.move) return
    const direction = event.key === 'ArrowUp' ? -1 : 1
    run(async () => {
      await keys.move!(direction)
      // The list re-renders in the new order; keep the keyboard on the moved row.
      await nextTick()
      row.focus()
    })
  } else if (event.key === 'Enter') run(keys.open)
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
  const experimentId = record.parent_id || ''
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
      ...orderEntries(observationIds(experimentId), record.id, (ids) =>
        arrangeObservations(experimentId, ids),
      ),
      {
        label: t('sortByDate'),
        icon: 'calendar_ltr',
        disabled: !hasCustomOrder(experimentId),
        run: () => arrangeObservations(experimentId, null),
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
      ...orderEntries(experimentIds(), record.id, arrangeExperiments),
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
    <section class="explorer-section experiments-section" :aria-label="t('experiments')">
      <header class="pane-header">
        <span
          >{{ t('experiments')
          }}<em v-if="store.experiments.length" class="pane-count">{{
            store.experiments.length
          }}</em></span
        >
        <button
          class="icon-button"
          :title="t('newExperiment')"
          :aria-label="t('newExperiment')"
          @click="commands.execute('experiment.new')"
        >
          <Icon name="add" :size="16" />
        </button>
      </header>
      <div class="tree" role="tree" data-sort-scroll>
        <div v-if="!store.experiments.length" class="pane-empty">
          <Icon name="beaker" :size="28" />
          <span>{{ t('emptyExperiments') }}</span>
          <button class="button primary" @click="commands.execute('experiment.new')">
            {{ t('newExperiment') }}
          </button>
        </div>
        <div
          v-for="experiment in store.experiments"
          :key="experiment.id"
          class="tree-node experiment-node"
          role="treeitem"
          :aria-expanded="expanded(experiment.id)"
          data-sort-group="experiments"
          :data-sort-id="experiment.id"
        >
          <div
            class="tree-row experiment-row"
            :class="{ active: store.experimentId === experiment.id && !store.observationId }"
            tabindex="0"
            data-row
            data-sort-anchor
            :title="`${experiment.name} · ${experiment.code}`"
            @pointerdown="startSort($event, arrangeExperiments)"
            @click="store.perform(() => store.selectExperiment(experiment.id))"
            @contextmenu="experimentMenu($event, experiment)"
            @keydown="
              rowKeys($event, {
                open: () => store.selectExperiment(experiment.id),
                remove: () => store.confirmDelete('experiment', experiment),
                menu: (menu) => experimentMenu(menu, experiment),
                expand: (open) => open !== expanded(experiment.id) && toggle(experiment.id),
                move: (direction) =>
                  step(experimentIds(), experiment.id, direction, arrangeExperiments),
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
            <span class="tree-code mono">{{ experiment.code }}</span>
            <span
              v-if="!expanded(experiment.id) && observationsOf(experiment.id).length"
              class="tree-count mono"
              >{{ observationsOf(experiment.id).length }}</span
            >
            <span class="tree-actions">
              <button
                class="tree-more"
                :title="t('newObservation')"
                :aria-label="t('newObservation')"
                @click.stop="store.perform(() => newObservation(experiment))"
              >
                <Icon name="camera_add" :size="14" />
              </button>
              <button
                class="tree-more"
                :aria-label="t('more')"
                @click.stop="experimentMenu($event, experiment)"
              >
                <Icon name="more_horizontal" :size="14" />
              </button>
            </span>
          </div>
          <div v-if="expanded(experiment.id)" class="tree-children" role="group">
            <div
              v-for="observation in observationsOf(experiment.id)"
              :key="observation.id"
              class="tree-node"
              :data-sort-group="`observations:${experiment.id}`"
              :data-sort-id="observation.id"
            >
              <div
                class="tree-row observation-row"
                :class="{ active: store.observationId === observation.id }"
                role="treeitem"
                tabindex="0"
                data-row
                data-sort-anchor
                :title="observation.name"
                @pointerdown="startSort($event, (ids) => arrangeObservations(experiment.id, ids))"
                @click="store.perform(() => store.openObservation(observation.id))"
                @contextmenu="observationMenu($event, observation)"
                @keydown="
                  rowKeys($event, {
                    open: () => store.openObservation(observation.id),
                    remove: () => store.confirmDelete('observation', observation),
                    menu: (menu) => observationMenu(menu, observation),
                    move: (direction) =>
                      step(observationIds(experiment.id), observation.id, direction, (ids) =>
                        arrangeObservations(experiment.id, ids),
                      ),
                  })
                "
              >
                <span class="tree-date mono">{{
                  shortDate(dataValue(observation, 'observed_at'))
                }}</span>
                <span class="tree-label">{{ observation.name }}</span>
                <span class="tree-status">
                  <Icon
                    v-if="(store.stats[observation.id]?.rasters || 0) > 0"
                    name="image"
                    :size="12"
                  />
                  <Icon
                    v-if="(store.stats[observation.id]?.plots || 0) > 0"
                    name="grid_dots"
                    :size="12"
                  />
                </span>
                <span class="tree-actions">
                  <button
                    class="tree-more"
                    :aria-label="t('more')"
                    @click.stop="observationMenu($event, observation)"
                  >
                    <Icon name="more_horizontal" :size="14" />
                  </button>
                </span>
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
                  <Icon name="image_multiple" :size="14" class="tree-icon" />
                  <span class="tree-label" :title="crop.name">{{ crop.name }}</span>
                  <span class="tree-badge">{{ cropCount(crop) }}</span>
                  <span class="tree-actions">
                    <button
                      class="tree-more"
                      :aria-label="t('more')"
                      @click.stop="layerMenu($event, crop)"
                    >
                      <Icon name="more_horizontal" :size="14" />
                    </button>
                  </span>
                </div>
              </template>
            </div>
            <button
              v-if="!observationsOf(experiment.id).length"
              class="tree-row tree-add"
              @click="store.perform(() => newObservation(experiment))"
            >
              <Icon name="add" :size="12" />{{ t('newObservation') }}
            </button>
          </div>
        </div>
      </div>
    </section>
    <section
      v-if="store.observationId"
      class="explorer-section layers-section"
      :aria-label="t('layers')"
    >
      <header class="pane-header">
        <span
          >{{ t('layers') }}<em class="pane-count">{{ store.layerStack.length }}</em></span
        >
        <button
          class="icon-button"
          :title="t('importRaster')"
          :aria-label="t('importRaster')"
          @click="commands.execute('data.raster')"
        >
          <Icon name="image_add" :size="16" />
        </button>
      </header>
      <div class="layer-list" data-sort-scroll>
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
        <div v-for="job in importing" :key="job.id" class="layer-row importing">
          <span class="spinner small" />
          <span class="layer-name">{{ job.message }}</span>
          <span class="tree-badge">{{ Math.round(job.progress * 100) }}%</span>
        </div>
        <template v-for="item in layerItems" :key="item.id">
          <div
            v-if="item.plot"
            class="layer-row plot-layer-row"
            :class="{ active: plotLayerActive, hidden: !store.overlays.plots }"
            tabindex="0"
            data-row
            data-sort-group="layers"
            :data-sort-id="PLOT_LAYER"
            @pointerdown="startSort($event, arrangeLayers)"
            @click="selectPlotLayer"
            @contextmenu="plotLayerMenu"
            @dblclick="store.perform(() => fitPlots('all'))"
            @keydown="
              rowKeys($event, {
                open: selectPlotLayer,
                menu: plotLayerMenu,
                toggle: () => (store.overlays.plots = !store.overlays.plots),
                move: (direction) => step(store.layerStack, PLOT_LAYER, direction, arrangeLayers),
              })
            "
          >
            <button
              class="layer-eye"
              :aria-label="t('visible')"
              @click.stop="store.overlays.plots = !store.overlays.plots"
            >
              <Icon :name="store.overlays.plots ? 'eye' : 'eye_off'" :size="14" />
            </button>
            <Icon name="grid_dots" :size="16" class="layer-icon plots" />
            <span class="layer-name">{{ t('plot') }}</span>
            <span v-if="store.dirty" class="dirty-dot" :title="t('unsaved')" />
            <span class="tree-badge">{{ store.collection.features.length }}</span>
            <span class="tree-actions">
              <button class="tree-more" :aria-label="t('more')" @click.stop="plotLayerMenu">
                <Icon name="more_horizontal" :size="14" />
              </button>
            </span>
          </div>
          <div
            v-else
            class="layer-row"
            :class="{
              active: store.datasetId === item.id && !plotLayerActive,
              hidden:
                item.record.data.kind === 'raster' && item.record.data.style?.visible === false,
            }"
            tabindex="0"
            data-row
            data-sort-group="layers"
            :data-sort-id="item.id"
            @pointerdown="startSort($event, arrangeLayers)"
            @click="selectLayer(item.record)"
            @dblclick="zoomTo(item.record)"
            @contextmenu="layerMenu($event, item.record)"
            @keydown="
              rowKeys($event, {
                open: () => selectLayer(item.record),
                rename: () => startRename(item.record),
                remove: () => removeLayer(item.record),
                menu: (menu) => layerMenu(menu, item.record),
                toggle:
                  item.record.data.kind === 'raster'
                    ? () => setVisible(item.record, item.record.data.style?.visible === false)
                    : undefined,
                move: (direction) => step(store.layerStack, item.id, direction, arrangeLayers),
              })
            "
          >
            <button
              v-if="item.record.data.kind === 'raster'"
              class="layer-eye"
              :aria-label="t('visible')"
              @click.stop="
                store.perform(() =>
                  setVisible(item.record, item.record.data.style?.visible === false),
                )
              "
            >
              <Icon
                :name="item.record.data.style?.visible === false ? 'eye_off' : 'eye'"
                :size="14"
              />
            </button>
            <span v-else class="layer-eye" />
            <Icon
              :name="
                item.record.data.kind === 'raster'
                  ? 'image'
                  : item.record.data.kind === 'table'
                    ? 'document_table'
                    : 'cube'
              "
              :size="16"
              class="layer-icon"
            />
            <input
              v-if="renaming === item.id"
              ref="renameInput"
              v-model="renameValue"
              class="rename-input"
              :aria-label="t('rename')"
              @click.stop
              @keydown.enter="store.perform(() => finishRename(item.record))"
              @keydown.escape.stop="renaming = ''"
              @blur="store.perform(() => finishRename(item.record))"
            />
            <span v-else class="layer-name" :title="item.record.name">{{ item.record.name }}</span>
            <span class="tree-actions">
              <button
                class="tree-more"
                :aria-label="t('more')"
                @click.stop="layerMenu($event, item.record)"
              >
                <Icon name="more_horizontal" :size="14" />
              </button>
            </span>
          </div>
        </template>
        <div v-if="!store.listedDatasets.length && !importing.length" class="pane-empty compact">
          <Icon name="image" :size="24" />
          <span>{{ t('emptyRaster') }}</span>
          <button class="button primary" @click="commands.execute('data.raster')">
            {{ t('importRaster') }}
          </button>
        </div>
      </div>
    </section>
  </div>
</template>
