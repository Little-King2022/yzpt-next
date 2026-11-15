<!-- SPDX-License-Identifier: AGPL-3.0-only -->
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
  type ColDef,
} from 'ag-grid-community'
import { ElMessageBox } from 'element-plus'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
ModuleRegistry.registerModules([AllCommunityModule])
const props = defineProps<{ type: string }>()
const store = useWorkbench(),
  search = ref(''),
  grid = ref<GridApi>(),
  tableRows = ref<Record<string, unknown>[]>([])
const offset = ref(0),
  total = ref(0),
  definitions = ref<components['schemas']['PlotFieldInput'][]>([])
const featureKey = (feature: (typeof store.collection.features)[number], index: number) =>
  String(feature.id || feature.properties?._key || index)
const rows = computed<Record<string, any>[]>(() => {
  if (props.type === 'attributes')
    return store.collection.features.map((feature, index) => ({
      ...feature.properties,
      _key: featureKey(feature, index),
    }))
  if (props.type === 'table')
    return tableRows.value.map((row, index) => ({ ...row, _key: String(index) }))
  const records =
    props.type === 'experiments'
      ? store.experiments
      : props.type === 'observations'
        ? store.observations
        : store.datasets
  return records.map((record) => ({
    id: record.id,
    code: record.code,
    name: record.name,
    created_at: record.created_at,
    ...record.data,
  }))
})
const columns = computed<ColDef[]>(() => {
  if (props.type === 'attributes')
    return [
      { field: 'plot_code', headerName: t('plotCode'), minWidth: 210 },
      { field: 'name', headerName: t('name'), editable: true },
      { field: 'variety', headerName: t('variety'), editable: true },
      {
        field: 'area_m2',
        headerName: t('areaM2'),
        valueFormatter: ({ value }) => (value === undefined ? '—' : Number(value).toFixed(2)),
      },
      ...Object.keys(rows.value[0] || {})
        .filter(
          (key) =>
            ![
              'plot_code',
              'name',
              'variety',
              'area_m2',
              '_key',
              'bbox',
              'centroid_lon',
              'centroid_lat',
              'region_code',
              'field_id',
              'plot_seq',
            ].includes(key),
        )
        .filter((field) => !definitions.value.some((definition) => definition.key === field))
        .map((field): ColDef => ({
          field,
          headerName:
            field === 'source'
              ? t('source')
              : field === 'field_code'
                ? t('fieldCode')
                : field === 'experiment_code'
                  ? t('experimentCode')
                  : field,
          editable: !['source', 'field_code', 'experiment_code'].includes(field),
          valueFormatter:
            field === 'source'
              ? ({ value }) =>
                  ({
                    manual: t('manualSource'),
                    template: t('templateSource'),
                    auto: t('autoSource'),
                  })[value as 'manual' | 'template' | 'auto'] || value
              : undefined,
        })),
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
    ]
  if (props.type === 'table')
    return Object.keys(rows.value[0] || {})
      .filter((field) => field !== '_key')
      .map((field) => ({ field, headerName: field }))
  return [
    { field: 'name', headerName: t('name'), minWidth: 180 },
    { field: 'code', headerName: t('code') },
    ...(props.type === 'catalog'
      ? [
          { field: 'kind', headerName: t('format') },
          { field: 'format', headerName: t('format') },
          { field: 'crs', headerName: t('crs') },
          {
            field: 'size_bytes',
            headerName: t('size'),
            valueFormatter: ({ value }: { value: unknown }) =>
              `${(Number(value) / 1048576).toFixed(2)} MB`,
          },
        ]
      : []),
    { field: 'created_at', headerName: t('createdAt'), minWidth: 180 },
  ]
})
function ready(event: GridReadyEvent) {
  grid.value = event.api
  syncSelection()
}
function selected() {
  if (props.type === 'attributes')
    store.selectedIds = (grid.value?.getSelectedRows() || []).map((row) => row._key)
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
async function remove() {
  const record = grid.value?.getSelectedRows()[0]
  if (!record) return
  try {
    await ElMessageBox.confirm(`${t('deleteConfirm')}「${record.name}」？`, t('confirm'), {
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
    })
  } catch {
    return
  }
  if (props.type === 'experiments')
    unwrap(
      await api().DELETE('/api/v1/experiments/{identifier}', {
        params: { path: { identifier: record.id } },
      }),
    )
  else if (props.type === 'observations')
    unwrap(
      await api().DELETE('/api/v1/observations/{identifier}', {
        params: { path: { identifier: record.id } },
      }),
    )
  await store.refresh()
}
async function openRecord(record: Record<string, any>) {
  if (props.type === 'observations') void store.perform(() => store.switchObservation(record.id))
  if (props.type === 'experiments') {
    await store.selectExperiment(record.id)
    store.dialog = 'editExperiment'
  }
  if (props.type === 'catalog') {
    store.datasetId = record.id
    store.openDocument(record.kind === 'table' ? 'table' : 'metadata')
  }
}
async function loadTable() {
  if (props.type === 'table' && store.datasetId) {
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
}
watch(() => store.selectedIds, syncSelection, { deep: true })
watch(
  () => store.datasetId,
  () => {
    offset.value = 0
    void store.perform(loadTable)
  },
)
async function loadDefinitions() {
  if (props.type === 'attributes')
    definitions.value = unwrap(await api().GET('/api/v1/plot-fields'))
}
function turnPage(delta: number) {
  offset.value = Math.max(0, offset.value + delta)
  void store.perform(loadTable)
}
watch(
  () => store.dialog,
  () => {
    if (!store.dialog) void store.perform(loadDefinitions)
  },
)
onMounted(() => {
  void store.perform(loadTable)
  void store.perform(loadDefinitions)
})
</script>
<template>
  <div class="data-grid">
    <div class="grid-toolbar">
      <template v-if="type === 'table'"
        ><button :disabled="offset === 0" @click="turnPage(-500)">{{ t('prevPage') }}</button
        ><button :disabled="offset + 500 >= total" @click="turnPage(500)">
          {{ t('nextPage') }}
        </button></template
      >
      <el-input v-model="search" :aria-label="t('query')" clearable /><span
        >{{
          type === 'table'
            ? `${offset + 1}–${offset + rows.length} / ${total}`
            : rows.length.toLocaleString()
        }}
        {{ t('count') }}</span
      ><button v-if="['experiments', 'observations'].includes(type)" @click="store.perform(remove)">
        {{ t('remove') }}
      </button>
    </div>
    <AgGridVue
      :locale-text="AG_GRID_LOCALE_CN"
      style="flex: 1; min-height: 0"
      :theme="
        themeQuartz.withParams({
          accentColor: '#20866a',
          fontFamily: 'Segoe UI, Microsoft YaHei UI',
          fontSize: 12,
          rowHeight: 28,
          headerHeight: 30,
          backgroundColor: store.theme === 'dark' ? '#202a28' : '#ffffff',
          foregroundColor: store.theme === 'dark' ? '#dae7e2' : '#263f36',
        })
      "
      :row-data="rows"
      :column-defs="columns"
      :default-col-def="{ sortable: true, filter: true, resizable: true, flex: 1, minWidth: 100 }"
      :row-selection="{ mode: type === 'attributes' ? 'multiRow' : 'singleRow' }"
      :get-row-id="
        (params: any) => String(params.data._key || params.data.id || params.node?.rowIndex)
      "
      :quick-filter-text="search"
      @grid-ready="ready"
      @selection-changed="selected"
      :read-only-edit="true"
      @cell-edit-request="changed"
      @row-double-clicked="(event: any) => openRecord(event.data)"
    />
  </div>
</template>
