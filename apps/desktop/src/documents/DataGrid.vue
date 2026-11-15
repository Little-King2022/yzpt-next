<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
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
import { tools, type ToolId } from '../app/tools'
import { revealDataset } from '../app/datasetActions'
ModuleRegistry.registerModules([AllCommunityModule])

const props = defineProps<{ type: string }>()
const store = useWorkbench(),
  commands = useCommands(),
  { definitions, load } = usePlotFields()
const search = ref(''),
  grid = ref<GridApi>(),
  tableRows = ref<Record<string, unknown>[]>([]),
  catalog = ref<RecordView[]>([])
const offset = ref(0),
  total = ref(0)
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
    provenance_tool: tools[
      (record.data.meta?.provenance as { tool?: ToolId } | undefined)?.tool as ToolId
    ]?.title
      ? t(tools[(record.data.meta?.provenance as { tool: ToolId }).tool].title)
      : '',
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
const theme = computed(() =>
  themeQuartz.withParams({
    accentColor: store.theme === 'dark' ? '#4cc79a' : '#187354',
    fontFamily: '"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", sans-serif',
    fontSize: 12,
    rowHeight: 28,
    headerHeight: 30,
    spacing: 6,
    borderRadius: 4,
    wrapperBorderRadius: 0,
    wrapperBorder: false,
    headerFontWeight: 600,
    backgroundColor: store.theme === 'dark' ? '#1d2322' : '#ffffff',
    foregroundColor: store.theme === 'dark' ? '#e4ebe8' : '#1c2b26',
    headerBackgroundColor: store.theme === 'dark' ? '#232a29' : '#f6f8f7',
    borderColor: store.theme === 'dark' ? '#323b39' : '#e2e8e5',
    oddRowBackgroundColor: store.theme === 'dark' ? '#1f2625' : '#fbfcfb',
    selectedRowBackgroundColor: store.theme === 'dark' ? '#1f3a31' : '#e3f1eb',
  }),
)
function ready(event: GridReadyEvent) {
  grid.value = event.api
  syncSelection()
}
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
    await store.openObservation(record.parent_id)
    store.datasetId = record.id
    store.inspectorFocus = 'layer'
    if (record.kind === 'table') store.openDocument('table')
    if (record.kind === 'plot_crop' && !store.panels.inspector) store.togglePanel('inspector')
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
  if (props.type !== 'table' || !store.datasetId || store.activeDataset?.data.kind !== 'table')
    return
  const result = unwrap(
    await api().GET('/api/v1/datasets/{identifier}/rows', {
      params: {
        path: { identifier: store.datasetId },
        query: { offset: offset.value, limit: 500 },
      },
    }),
  )
  tableRows.value = result.rows
  total.value = result.total
}
async function loadCatalog() {
  if (props.type === 'catalog') catalog.value = unwrap(await api().GET('/api/v1/datasets'))
}
watch(() => store.selectedIds, syncSelection, { deep: true })
watch(
  () => store.datasetId,
  () => {
    offset.value = 0
    void store.perform(loadTable)
  },
)
watch(
  () => store.dialog,
  (value) => {
    if (!value && props.type === 'attributes') void store.perform(() => load(true))
  },
)
watch(
  () => store.stats,
  () => void store.perform(loadCatalog),
)
function turnPage(delta: number) {
  offset.value = Math.max(0, offset.value + delta)
  void store.perform(loadTable)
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
          >{{ offset + 1 }}–{{ offset + rows.length }} / {{ total }}</template
        >
        <template v-else>{{ rows.length.toLocaleString() }} {{ t('count') }}</template>
      </span>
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
