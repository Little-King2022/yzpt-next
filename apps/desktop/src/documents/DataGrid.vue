<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { AgGridVue } from 'ag-grid-vue3'
import { AG_GRID_LOCALE_CN } from '@ag-grid-community/locale'
import {
  AllCommunityModule,
  ModuleRegistry,
  themeQuartz,
  type GridApi,
  type GridReadyEvent,
  type CellEditRequestEvent,
  type CellContextMenuEvent,
  type ColDef,
} from 'ag-grid-community'
import { useWorkbench, type RecordView } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { usePlotFields, featureKey } from '../app/plotFields'
import { t, format, type TextKey } from '../app/i18n'
import { api, unwrap } from '../api/client'
import Icon from '../app/Icon.vue'
import { showContextMenu, commandEntry } from '../app/contextMenu'
import { plotCodes, copyText, fitPlots, removePlots } from '../app/plotActions'
import { preprocessingTitle } from '../app/tools'
import { revealDataset } from '../app/datasetActions'
ModuleRegistry.registerModules([AllCommunityModule])

const props = defineProps<{ type: string; collapsible?: boolean }>()
const emit = defineEmits<{ collapse: [] }>()
const store = useWorkbench(),
  commands = useCommands(),
  { definitions, load } = usePlotFields()
const search = ref(''),
  grid = ref<GridApi>(),
  tableRows = ref<Record<string, unknown>[]>([]),
  catalog = ref<RecordView[]>([])
const offset = ref(0),
  total = ref(0)
const table = computed(() =>
  props.type === 'table' && store.tableDocument?.workspace === store.workspace.path
    ? store.tableDocument
    : null,
)
let tableRequest = 0
onUnmounted(() => { tableRequest++ })
const hidden = new Set([
  '_key',
  'bbox',
  'centroid_lon',
  'centroid_lat',
  'region_code',
  'field_id',
  'plot_seq',
])
const known: Record<string, TextKey> = {
  source: 'source',
  field_code: 'fieldCode',
  experiment_code: 'experimentCode',
  row: 'row',
  col: 'col',
  confidence: 'confidence',
}
const sourceLabel: Record<string, TextKey> = {
  manual: 'manualSource',
  template: 'templateSource',
  auto: 'autoSource',
}
const kindLabel: Record<string, TextKey> = {
  plot_crop: 'plotCrop',
  raster: 'raster',
  table: 'table',
  pointcloud: 'pointcloud',
}
const rows = computed<Record<string, any>[]>(() => {
  if (props.type === 'attributes')
    return store.collection.features.map((feature, index) => ({
      ...feature.properties,
      _key: featureKey(feature, index),
    }))
  if (props.type === 'table')
    return tableRows.value.map((row, index) => ({ ...row, _key: String(index) }))
  return catalog.value.map((record) => ({
    id: record.id,
    name: record.name,
    observation: store.observations.find((item) => item.id === record.parent_id)?.name || '—',
    kind: record.data.kind,
    format: record.data.format,
    crs: record.data.crs,
    size_bytes: record.data.size_bytes,
    created_at: record.created_at,
    parent_id: record.parent_id,
    provenance_tool: preprocessingTitle((record.data.meta?.provenance as { tool?: string } | undefined)?.tool),
    provenance_inputs: (
      (record.data.meta?.provenance as { inputs?: string[] } | undefined)?.inputs || []
    )
      .map((id) => catalog.value.find((item) => item.id === id)?.name || id)
      .join(', '),
    item_count: (record.data.meta?.items as unknown[] | undefined)?.length,
  }))
})
const columns = computed<ColDef[]>(() => {
  if (props.type === 'attributes') {
    const extra = new Set<string>()
    for (const row of rows.value) for (const key of Object.keys(row)) extra.add(key)
    const fixed = ['plot_code', 'name', 'variety', 'area_m2']
    const defined = new Set(definitions.value.map((item) => item.key))
    return [
      {
        field: 'plot_code',
        headerName: t('plotCode'),
        minWidth: 190,
        pinned: 'left',
        cellClass: 'mono',
      },
      { field: 'name', headerName: t('name'), editable: true, minWidth: 90 },
      { field: 'variety', headerName: t('variety'), editable: true, minWidth: 110 },
      ...definitions.value.map((definition): ColDef => ({
        field: definition.key,
        headerName: definition.label,
        editable: true,
        cellDataType: definition.type === 'number' ? 'number' : 'text',
        cellEditor:
          definition.type === 'enum'
            ? 'agSelectCellEditor'
            : definition.type === 'date'
              ? 'agDateStringCellEditor'
              : undefined,
        cellEditorParams:
          definition.type === 'enum' ? { values: definition.enumeration } : undefined,
      })),
      {
        field: 'area_m2',
        headerName: `${t('areaM2')} (m²)`,
        type: 'numericColumn',
        cellClass: 'mono',
        valueFormatter: ({ value }) => (value === undefined ? '—' : Number(value).toFixed(2)),
      },
      ...[...extra]
        .filter((key) => !fixed.includes(key) && !hidden.has(key) && !defined.has(key))
        .map((field): ColDef => ({
          field,
          headerName: known[field] ? t(known[field]) : field,
          editable: ![
            'source',
            'field_code',
            'experiment_code',
            'confidence',
            'row',
            'col',
          ].includes(field),
          valueFormatter:
            field === 'source'
              ? ({ value }) => (sourceLabel[value] ? t(sourceLabel[value]) : value)
              : field === 'confidence'
                ? ({ value }) => (typeof value === 'number' ? value.toFixed(2) : '')
                : undefined,
        })),
    ]
  }
  if (props.type === 'table')
    return Object.keys(rows.value[0] || {})
      .filter((field) => field !== '_key')
      .map((field) => ({ field, headerName: field }))
  return [
    { field: 'name', headerName: t('name'), minWidth: 200 },
    { field: 'observation', headerName: t('observation') },
    { field: 'provenance_tool', headerName: t('provenanceTool') },
    { field: 'provenance_inputs', headerName: t('provenanceInputs'), minWidth: 180 },
    { field: 'item_count', headerName: t('itemCount') },
    {
      field: 'kind',
      headerName: t('format'),
      valueFormatter: ({ value }) => (kindLabel[value] ? t(kindLabel[value]) : value),
    },
    { field: 'format', headerName: 'Format' },
    { field: 'crs', headerName: t('crs'), cellClass: 'mono' },
    {
      field: 'size_bytes',
      headerName: t('size'),
      type: 'numericColumn',
      cellClass: 'mono',
      valueFormatter: ({ value }) => `${(Number(value) / 1048576).toFixed(1)} MB`,
    },
    {
      field: 'created_at',
      headerName: t('createdAt'),
      cellClass: 'mono',
      valueFormatter: ({ value }) =>
        value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '',
    },
  ]
})
// Grid colours resolve from the active style tokens, so style and theme switches need no rebuild.
const theme = themeQuartz.withParams({
  accentColor: 'var(--yz-accent)',
  fontFamily: 'var(--yz-font)',
  fontSize: 12,
  rowHeight: 30,
  headerHeight: 32,
  spacing: 6,
  borderRadius: 4,
  wrapperBorderRadius: 0,
  wrapperBorder: false,
  headerFontWeight: 600,
  backgroundColor: 'var(--yz-panel)',
  foregroundColor: 'var(--yz-text)',
  headerBackgroundColor: 'var(--yz-subtle)',
  headerTextColor: 'var(--yz-muted)',
  borderColor: 'var(--yz-border)',
  oddRowBackgroundColor: 'color-mix(in srgb, var(--yz-subtle) 55%, var(--yz-panel))',
  selectedRowBackgroundColor: 'var(--yz-selected)',
  rowHoverColor: 'var(--yz-hover)',
})
function ready(event: GridReadyEvent) {
  grid.value = event.api
  syncSelection()
}
function finishEditing() {
  grid.value?.stopEditing()
}
defineExpose({ finishEditing })
function selected() {
  if (props.type !== 'attributes') return
  const next = (grid.value?.getSelectedRows() || []).map((row) => row._key)
  if (JSON.stringify(next) !== JSON.stringify(store.selectedIds)) store.selectedIds = next
}
function syncSelection() {
  if (props.type === 'attributes')
    grid.value?.forEachNode((node) => {
      const next = store.selectedIds.includes(node.data._key)
      if (node.isSelected() !== next) node.setSelected(next, false, 'api')
    })
}
function changed(event: CellEditRequestEvent) {
  // Publish edits through Pinia before rendering them, keeping UI and undo history in sync.
  const collection = structuredClone(store.collection)
  const index = collection.features.findIndex(
    (feature, i) => featureKey(feature, i) === event.data._key,
  )
  if (index >= 0) {
    collection.features[index].properties = {
      ...collection.features[index].properties,
      [event.colDef.field!]: event.newValue,
    }
    store.edited(collection)
  }
}
async function openRecord(record: Record<string, any>) {
  if (props.type === 'catalog' && record.parent_id) {
    if (!(await store.switchObservation(record.parent_id))) return
    if (!store.datasets.some((item) => item.id === record.id)) return
    store.datasetId = record.id
    store.inspectorFocus = 'layer'
    if (record.kind === 'table') store.openDocument('table')
    else store.openDocument('map')
    if (record.kind === 'plot_crop' && !store.inspectorVisible) store.togglePanel('inspector')
  }
}
function cellMenu(event: CellContextMenuEvent) {
  const mouse = event.event as MouseEvent | null
  if (!mouse || !event.data) return
  const value = event.value == null ? '' : String(event.value)
  const copyValue = {
    label: t('copyValue'),
    icon: 'copy',
    disabled: !value,
    run: () => copyText(value),
  }
  if (props.type === 'attributes') {
    const key = String(event.data._key)
    if (!store.selectedIds.includes(key)) store.selectedIds = [key]
    const ids = store.selectedIds.slice(),
      codes = plotCodes(ids)
    showContextMenu(
      mouse,
      [
        { label: t('zoomToSelection'), icon: 'zoom_fit', run: () => fitPlots('selection') },
        commandEntry('plot.batchEdit'),
        copyValue,
        {
          label: t('copyCode'),
          icon: 'copy',
          disabled: !codes.length,
          run: () => copyText(codes.join('\n')),
        },
        commandEntry('map.clear', { divided: true }),
        {
          label: t('remove'),
          icon: 'delete',
          danger: true,
          divided: true,
          shortcut: 'Delete',
          run: () => removePlots(ids),
        },
      ],
      ids.length > 1 ? format('countSelected', ids.length) : codes[0] || '',
    )
    return
  }
  if (props.type === 'catalog')
    showContextMenu(
      mouse,
      [
        { label: t('open'), icon: 'open', run: () => openRecord(event.data!) },
        {
          label: t('openFolder'),
          icon: 'folder_open',
          run: () => store.perform(() => revealDataset(event.data!.id)),
        },
        copyValue,
      ],
      String(event.data.name || ''),
    )
  else showContextMenu(mouse, [copyValue])
}
async function loadTable() {
  const target = table.value
  const request = ++tableRequest
  const pageOffset = offset.value
  if (!target) return
  try {
    const response = await api().GET('/api/v1/datasets/{identifier}/rows', {
      params: {
        path: { identifier: target.id },
        query: { offset: pageOffset, limit: 500 },
      },
    })
    if (request !== tableRequest || target.id !== table.value?.id || target.workspace !== table.value.workspace) return
    const result = unwrap(response)
    tableRows.value = result.rows
    total.value = result.total
  } catch (error) {
    if (request === tableRequest && target.id === table.value?.id && target.workspace === table.value.workspace) throw error
  }
}
async function loadCatalog() {
  if (props.type !== 'catalog') return
  const workspace = store.workspace
  const response = await api().GET('/api/v1/datasets')
  if (store.workspace === workspace) catalog.value = unwrap(response)
}
watch(() => store.selectedIds, syncSelection, { deep: true })
watch(
  [() => table.value?.workspace, () => table.value?.id],
  () => {
    offset.value = 0
    tableRows.value = []
    total.value = 0
    search.value = ''
    if (props.type === 'table') {
      grid.value?.resetColumnState()
      grid.value?.setFilterModel(null)
    }
    void store.perform(loadTable)
  },
  { immediate: true },
)
watch(
  () => store.dialog,
  (value) => {
    if (!value && props.type === 'attributes') void store.perform(() => load(true))
  },
)
watch(
  [() => store.stats, () => store.workspace],
  () => void store.perform(loadCatalog),
)
function turnPage(delta: number) {
  offset.value = Math.max(0, offset.value + delta)
  tableRows.value = []
}
onMounted(() => {
  void store.perform(loadTable)
  void store.perform(loadCatalog)
  if (props.type === 'attributes') void store.perform(() => load())
})
</script>
<template>
  <div class="document grid-document">
    <div class="grid-toolbar">
      <div class="search-box">
        <Icon name="search" :size="14" />
        <input v-model="search" :placeholder="t('search')" :aria-label="t('search')" />
      </div>
      <template v-if="type === 'attributes'">
        <button
          class="button small"
          :disabled="!store.selectedIds.length"
          @click="commands.execute('plot.batchEdit')"
        >
          <Icon name="table_edit" :size="14" />{{ t('batchEdit') }}
        </button>
        <button class="button small" @click="commands.execute('plot.fields')">
          <Icon name="tag" :size="14" />{{ t('plotFields') }}
        </button>
      </template>
      <template v-if="type === 'table'">
        <strong v-if="table">{{ table.name }}</strong>
        <button class="button small" :disabled="offset === 0" @click="turnPage(-500)">
          {{ t('prevPage') }}
        </button>
        <button class="button small" :disabled="offset + 500 >= total" @click="turnPage(500)">
          {{ t('nextPage') }}
        </button>
      </template>
      <span class="spacer" />
      <span class="muted mono">
        <template v-if="type === 'attributes' && store.selectedIds.length"
          >{{ format('countSelected', store.selectedIds.length) }} /
        </template>
        <template v-if="type === 'table'"
          >{{ rows.length ? offset + 1 : 0 }}–{{ rows.length ? offset + rows.length : 0 }} / {{ total }}</template
        >
        <template v-else>{{ rows.length.toLocaleString() }} {{ t('count') }}</template>
      </span>
      <button v-if="type === 'attributes' && collapsible" type="button" class="icon-button"
        :aria-label="t('collapseAttributes')" :title="t('collapseAttributes')"
        @click="emit('collapse')">
        <Icon name="chevron_down" :size="16" />
      </button>
    </div>
    <AgGridVue
      :locale-text="AG_GRID_LOCALE_CN"
      class="grid"
      :theme="theme"
      :row-data="rows"
      :column-defs="columns"
      :default-col-def="{ sortable: true, filter: true, resizable: true, flex: 1, minWidth: 90 }"
      :row-selection="
        type === 'attributes'
          ? { mode: 'multiRow', enableClickSelection: true }
          : { mode: 'singleRow', checkboxes: false, enableClickSelection: true }
      "
      :get-row-id="
        (params: any) => String(params.data._key || params.data.id || params.node?.rowIndex)
      "
      :quick-filter-text="search"
      :read-only-edit="true"
      :prevent-default-on-context-menu="true"
      @grid-ready="ready"
      @selection-changed="selected"
      @cell-edit-request="changed"
      @cell-context-menu="cellMenu"
      @row-double-clicked="(event: any) => openRecord(event.data)"
    />
  </div>
</template>
