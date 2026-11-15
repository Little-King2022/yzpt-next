<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import proj4 from 'proj4'
import { register } from 'ol/proj/proj4'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import type { components } from '../api/schema'

const store = useWorkbench(),
  saving = ref(false),
  advanced = ref(false),
  values = reactive<Record<string, any>>({}),
  inherited = ref<Record<string, unknown>>({})
const districts = ref<components['schemas']['District'][]>([]),
  dependencies = ref<components['schemas']['ThirdParty'][]>([]),
  plotFields = ref<components['schemas']['PlotFieldInput'][]>([])
const templates = ref<components['schemas']['Record'][]>([]),
  templateId = ref('')
type FormField = {
  key: string
  label: TextKey
  type?: 'number' | 'json' | 'select' | 'path' | 'datetime'
  options?: { label: string; value: string }[]
  min?: number
  max?: number
  step?: number
}
const option = (label: string, value: string) => ({ label, value })
const fields = computed<FormField[]>(() => {
  const id = store.dialog
  if (id === 'plotFields')
    return [
      { key: 'key', label: 'fieldKey' },
      { key: 'label', label: 'fieldLabel' },
      {
        key: 'type',
        label: 'fieldType',
        type: 'select',
        options: (['text', 'number', 'enum', 'date'] as const).map((type) =>
          option(
            t(
              (
                {
                  text: 'textType',
                  number: 'numberType',
                  enum: 'enumType',
                  date: 'dateType',
                } as const
              )[type],
            ),
            type,
          ),
        ),
      },
      {
        key: 'required',
        label: 'required',
        type: 'select',
        options: [option(t('yes'), 'true'), option(t('no'), 'false')],
      },
      { key: 'enumeration', label: 'enumeration' },
    ]
  if (id === 'batchEdit')
    return [
      {
        key: 'key',
        label: 'attribute',
        type: 'select',
        options: [
          option(t('name'), 'name'),
          option(t('variety'), 'variety'),
          ...plotFields.value.map((field) => option(field.label, field.key)),
        ],
      },
      { key: 'value', label: 'value' },
    ]
  if (id === 'project')
    return [
      { key: 'path', label: 'path', type: 'path' },
      { key: 'name', label: 'name' },
      { key: 'code', label: 'code' },
      { key: 'region_code', label: 'regionCode' },
      { key: 'default_params', label: 'defaultParams', type: 'json' },
    ]
  if (id === 'projectProperties')
    return [
      { key: 'name', label: 'name' },
      { key: 'owner', label: 'owner' },
      { key: 'description', label: 'description' },
      { key: 'default_params', label: 'defaultParams', type: 'json' },
    ]
  if (id === 'experiment' || id === 'editExperiment')
    return [
      { key: 'name', label: 'name' },
      { key: 'code', label: 'code' },
      { key: 'crop', label: 'crop' },
      { key: 'variety_desc', label: 'variety' },
      { key: 'field_count', label: 'fieldCount', type: 'number', min: 1, max: 99 },
      { key: 'plant_density', label: 'density', type: 'number', min: 0.001 },
      { key: 'soil.type', label: 'soilType' },
      { key: 'soil.ph', label: 'soilPh', type: 'number', min: 0, max: 14, step: 0.1 },
      {
        key: 'climate.temperature_c',
        label: 'temperature',
        type: 'number',
        min: -80,
        max: 80,
        step: 0.1,
      },
      { key: 'climate.precipitation_mm', label: 'precipitation', type: 'number', min: 0 },
      { key: 'fertilization.nitrogen_kg_ha', label: 'nitrogenDose', type: 'number', min: 0 },
      { key: 'fertilization.phosphorus_kg_ha', label: 'phosphorusDose', type: 'number', min: 0 },
      { key: 'fertilization.potassium_kg_ha', label: 'potassiumDose', type: 'number', min: 0 },
      { key: 'irrigation.method', label: 'irrigationMethod' },
      { key: 'irrigation.depth_mm', label: 'irrigationDepth', type: 'number', min: 0 },
      { key: 'plot_size.width_m', label: 'widthM', type: 'number', min: 0.01, step: 0.1 },
      { key: 'plot_size.height_m', label: 'heightM', type: 'number', min: 0.01, step: 0.1 },
      { key: 'params_override', label: 'overrideParams', type: 'json' },
    ]
  if (id === 'observation' || id === 'editObservation')
    return [
      { key: 'name', label: 'name' },
      { key: 'code', label: 'code' },
      { key: 'observed_at', label: 'observedAt', type: 'datetime' },
      { key: 'location', label: 'location' },
      {
        key: 'sensor_profile_id',
        label: 'sensor',
        type: 'select',
        options: store.sensors.map((item) => option(item.name, item.id)),
      },
      { key: 'flight.height_m', label: 'flightHeightM', type: 'number', min: 0.1 },
      { key: 'flight.overlap_percent', label: 'overlapPercent', type: 'number', min: 0, max: 100 },
      { key: 'flight.speed_mps', label: 'flightSpeed', type: 'number', min: 0.1, step: 0.1 },
      { key: 'remark', label: 'remark' },
      { key: 'params_override', label: 'overrideParams', type: 'json' },
    ]
  if (id === 'field')
    return [
      { key: 'name', label: 'name' },
      { key: 'code', label: 'fieldCode' },
      { key: 'crs', label: 'crs' },
    ]
  if (id === 'template')
    return [
      { key: 'name', label: 'name' },
      ...(
        [
          'rows',
          'columns',
          'width',
          'height',
          'gap_x',
          'gap_y',
          'angle',
          'origin_x',
          'origin_y',
        ] as const
      ).map((key) => ({
        key,
        label: (
          {
            rows: 'rows',
            columns: 'columns',
            width: 'width',
            height: 'height',
            gap_x: 'gapX',
            gap_y: 'gapY',
            angle: 'angle',
            origin_x: 'originX',
            origin_y: 'originY',
          } as const
        )[key],
        type: 'number' as const,
        min: ['rows', 'columns'].includes(key) ? 1 : undefined,
      })),
      { key: 'crs', label: 'crs' },
    ]
  if (id === 'apply')
    return [
      {
        key: 'source_observation_id',
        label: 'sourceObservation',
        type: 'select',
        options: store.observations
          .filter(
            (item) => item.id !== store.observationId && item.parent_id === store.experimentId,
          )
          .map((item) => option(item.name, item.id)),
      },
    ]
  if (id === 'export')
    return [
      {
        key: 'format',
        label: 'format',
        type: 'select',
        options: ['GeoJSON', 'GPKG', 'ESRI Shapefile'].map((value) => option(value, value)),
      },
    ]
  if (id === 'autoLabel')
    return [
      { key: 'model_path', label: 'modelPath', type: 'path' },
      { key: 'model_sha256', label: 'modelHash' },
      { key: 'model_source', label: 'modelSource' },
      {
        key: 'model_license',
        label: 'modelLicense',
        type: 'select',
        options: [
          'AGPL-3.0-only',
          'MIT',
          'Apache-2.0',
          'BSD-3-Clause',
          'LicenseRef-Private-Evaluation',
        ].map((value) =>
          option(value === 'LicenseRef-Private-Evaluation' ? t('privateEvaluation') : value, value),
        ),
      },
      {
        key: 'mode',
        label: 'inferenceMode',
        type: 'select',
        options: [option(t('overviewMode'), 'overview'), option(t('tiledMode'), 'tiled')],
      },
      { key: 'confidence', label: 'confidence', type: 'number', min: 0.01, max: 1, step: 0.05 },
      { key: 'iou', label: 'iou', type: 'number', min: 0.01, max: 1, step: 0.05 },
      { key: 'tile_size', label: 'tileSize', type: 'number', min: 256, max: 32768, step: 256 },
      {
        key: 'device',
        label: 'device',
        type: 'select',
        options: ['cuda:0', 'cpu'].map((value) => option(value, value)),
      },
    ]
  if (id === 'render')
    return [
      { key: 'bands', label: 'bands' },
      {
        key: 'stretch',
        label: 'stretch',
        type: 'select',
        options: ['minmax', 'percentile', 'std'].map((key) => option(t(key as TextKey), key)),
      },
      {
        key: 'colormap',
        label: 'colormap',
        type: 'select',
        options: ['viridis', 'plasma', 'magma', 'gray'].map((value) => option(value, value)),
      },
      { key: 'opacity', label: 'opacity', type: 'number', min: 0, max: 1, step: 0.1 },
    ]
  if (id === 'vectorStyle')
    return [
      {
        key: 'mode',
        label: 'mode',
        type: 'select',
        options: ['single', 'categorized', 'graduated'].map((key) =>
          option(t(key as TextKey), key),
        ),
      },
      { key: 'field', label: 'attribute' },
      { key: 'color', label: 'color' },
      { key: 'label', label: 'label' },
    ]
  if (id === 'goto')
    return [
      { key: 'lon', label: 'longitude', type: 'number', min: -180, max: 180 },
      { key: 'lat', label: 'latitude', type: 'number', min: -85, max: 85 },
    ]
  if (id === 'sensor')
    return [
      { key: 'name', label: 'name' },
      {
        key: 'kind',
        label: 'sensor',
        type: 'select',
        options: ['rgb', 'multispectral', 'lidar'].map((value) => option(value, value)),
      },
      { key: 'bands', label: 'bands', type: 'json' },
    ]
  return []
})
const titles: Record<string, TextKey> = {
  plotFields: 'plotFields',
  batchEdit: 'batchEdit',
  licenses: 'licenses',
  project: 'newProject',
  projectProperties: 'projectProperties',
  experiment: 'newExperiment',
  editExperiment: 'editExperiment',
  observation: 'newObservation',
  editObservation: 'editObservation',
  template: 'template',
  field: 'field',
  apply: 'applyPlots',
  export: 'exportPlots',
  autoLabel: 'autoLabel',
  render: 'render',
  vectorStyle: 'vectorStyle',
  goto: 'goto',
  sensor: 'sensor',
  about: 'about',
}
const title = computed(() => t(titles[store.dialog || ''] || 'advanced'))
const commonFields: Record<string, string[]> = {
  project: ['path', 'name', 'region_code'],
  experiment: ['name', 'crop', 'variety_desc'],
  observation: ['name', 'observed_at', 'sensor_profile_id'],
  editExperiment: ['name', 'crop', 'variety_desc'],
  editObservation: ['name', 'observed_at', 'sensor_profile_id'],
  field: ['name'],
}
function isCommon(key: string) {
  return !commonFields[store.dialog || ''] || commonFields[store.dialog || ''].includes(key)
}
watch(
  () => store.dialog,
  async (id) => {
    Object.keys(values).forEach((key) => delete values[key])
    inherited.value = {}
    advanced.value = false
    if (!id) return
    if (id === 'project' && !districts.value.length)
      districts.value = unwrap(await api().GET('/api/v1/districts'))
    if (id === 'licenses')
      dependencies.value = unwrap(await api().GET('/api/v1/about')).dependencies
    if (id === 'batchEdit') plotFields.value = unwrap(await api().GET('/api/v1/plot-fields'))
    if (id === 'template') templates.value = unwrap(await api().GET('/api/v1/plot-templates'))
    Object.assign(values, {
      name: '',
      code: '',
      default_params: '{}',
      params_override: '{}',
      soil: '{}',
      climate: '{}',
      fertilization: '{}',
      irrigation: '{}',
      plot_size: '{}',
      flight: '{}',
      crop: '水稻',
      field_count: 1,
      plant_density: undefined,
      observed_at: new Date().toISOString(),
      sensor_profile_id: store.sensors[0]?.id || '',
      region_code: '',
      rows: 3,
      columns: 4,
      width: 2,
      height: 5,
      gap_x: 0.5,
      gap_y: 0.5,
      angle: 0,
      origin_x: 0,
      origin_y: 0,
      crs: 'EPSG:3857',
      format: 'GeoJSON',
      model_license: '',
      mode: 'overview',
      confidence: 0.45,
      iou: 0.25,
      tile_size: 4096,
      device: 'cuda:0',
      bands: '1,2,3',
      stretch: 'percentile',
      opacity: 1,
      colormap: '',
      kind: 'multispectral',
    })
    const record =
      id === 'projectProperties'
        ? store.workspace.project
        : id === 'editExperiment'
          ? store.activeExperiment
          : id === 'editObservation'
            ? store.activeObservation
            : undefined
    if (record) {
      Object.assign(values, record.data)
      fields.value
        .filter((field) => field.type === 'json')
        .forEach((field) => {
          values[field.key] = JSON.stringify(record.data[field.key] || {}, null, 2)
        })
    }
    fields.value
      .filter((field) => field.key.includes('.'))
      .forEach((field) => {
        const [section, key] = field.key.split('.')
        const data = record?.data[section] as Record<string, unknown> | undefined
        values[field.key] = data?.[key]
      })
    if (id === 'field') {
      values.name = t('field')
      values.crs = store.activeDataset?.data.crs || 'EPSG:3857'
    }
    if (id === 'observation') {
      const previous = store.observations
        .filter((item) => item.parent_id === store.experimentId)
        .at(-1)
      values.sensor_profile_id = previous?.data.sensor_profile_id || store.sensors[0]?.id || ''
      values.location = previous?.data.location || ''
      values.name = `${new Date().toLocaleDateString('sv-SE')} ${t('observation')}`
    }
    if (id === 'plotFields')
      Object.assign(values, {
        key: '',
        label: '',
        type: 'text',
        required: 'false',
        enumeration: '',
      })
    if (id === 'vectorStyle') Object.assign(values, store.vectorStyle)
    if (id === 'render') {
      const style: Partial<components['schemas']['LayerStyle']> =
        store.activeDataset?.data.style || {}
      Object.assign(values, style)
      values.bands = (style.bands || [1]).join(',')
    }
    if (id === 'template') {
      values.name = t('template')
      const dataset =
        store.activeDataset || store.datasets.find((item) => item.data.kind === 'raster')
      if (dataset?.data.crs)
        await store.perform(async () => {
          const definition = unwrap(
            await api().GET('/api/v1/crs/{code}', { params: { path: { code: dataset.data.crs } } }),
          )
          if (!definition.definition.includes('+proj=longlat')) {
            proj4.defs(dataset.data.crs, definition.definition)
            register(proj4)
            values.crs = dataset.data.crs
          }
          if (dataset.data.bbox) {
            const bbox = dataset.data.bbox as number[]
            const center = proj4('EPSG:4326', values.crs, [
              (bbox[0] + bbox[2]) / 2,
              (bbox[1] + bbox[3]) / 2,
            ])
            values.origin_x = center[0]
            values.origin_y = center[1]
          }
        })
    }
    if (id === 'observation' || id === 'editObservation')
      await store.perform(async () => {
        const kind = id === 'editObservation' ? 'observation' : 'experiment',
          identifier = id === 'editObservation' ? store.observationId : store.experimentId
        const result = unwrap(
          await api().GET('/api/v1/effective-params/{kind}/{identifier}', {
            params: { path: { kind, identifier } },
          }),
        )
        inherited.value = result
      })
  },
)
async function choosePath(key: string) {
  const paths = await window.yzpt.dialogs.open(key === 'model_path' ? 'model' : 'directory')
  if (paths[0]) {
    values[key] = paths[0]
    if (key === 'model_path') {
      await store.perform(async () => {
        const model = unwrap(
          await api().POST('/api/v1/models:inspect', { body: { path: paths[0] } }),
        )
        values.model_sha256 = model.sha256
        values.model_source = model.source
      })
    }
    if (key === 'path' && !values.name) values.name = paths[0].split(/[\\/]/).filter(Boolean).at(-1)
  }
}
function suggestions(query: string, callback: (items: { value: string; label: string }[]) => void) {
  callback(
    districts.value
      .filter((district) => district.code.includes(query) || district.name.includes(query))
      .slice(0, 40)
      .map((district) => ({ value: district.code, label: `${district.code} ${district.name}` })),
  )
}
watch(templateId, (id) => {
  const record = templates.value.find((item) => item.id === id)
  if (record) Object.assign(values, record.data)
})
async function submit() {
  saving.value = true
  await store.perform(async () => {
    const id = store.dialog
    const data: Record<string, any> = {}
    for (const field of fields.value) {
      if (field.key === 'code' && !values.code) continue
      if (field.type === 'number' && (values[field.key] == null || values[field.key] === ''))
        continue
      if (field.key.includes('.')) {
        const [section, key] = field.key.split('.')
        if (
          values[field.key] !== undefined &&
          values[field.key] !== null &&
          values[field.key] !== ''
        ) {
          data[section] ||= {}
          data[section][key] = values[field.key]
        }
        continue
      }
      if (field.type === 'json') {
        try {
          data[field.key] = JSON.parse(values[field.key] || '{}')
        } catch {
          throw new Error(t('jsonError'))
        }
      } else data[field.key] = values[field.key] ?? ''
    }
    if (id === 'plotFields') {
      unwrap(
        await api().POST('/api/v1/plot-fields', {
          body: {
            ...data,
            required: data.required === 'true',
            enumeration: String(data.enumeration)
              .split(',')
              .map((item) => item.trim())
              .filter(Boolean),
          } as components['schemas']['PlotFieldInput'],
        }),
      )
      store.dialog = null
      return
    }
    if (id === 'batchEdit') {
      const definition = plotFields.value.find((field) => field.key === data.key)
      const value = definition?.type === 'number' ? Number(data.value) : data.value
      const collection = structuredClone(store.collection)
      collection.features.forEach((feature, index) => {
        if (store.selectedIds.includes(String(feature.id || feature.properties?._key || index)))
          feature.properties = { ...feature.properties, [data.key]: value }
      })
      store.edited(collection)
      store.dialog = null
      return
    }
    if (id === 'project') await store.newWorkspace(data as components['schemas']['WorkspaceCreate'])
    else if (id === 'projectProperties') {
      unwrap(
        await api().PUT('/api/v1/project', {
          body: data as components['schemas']['ProjectUpdate'],
        }),
      )
      store.workspace = unwrap(await api().GET('/api/v1/workspace'))
    } else if (id === 'experiment' || id === 'editExperiment') {
      if (id === 'experiment' && !(await store.allowLeave())) return
      const body = data as components['schemas']['ExperimentInput']
      const record = unwrap(
        id === 'experiment'
          ? await api().POST('/api/v1/experiments', { body })
          : await api().PUT('/api/v1/experiments/{identifier}', {
              params: { path: { identifier: store.experimentId } },
              body,
            }),
      )
      await store.refresh()
      if (id === 'experiment') await store.selectExperiment(record.id)
    } else if (id === 'observation' || id === 'editObservation') {
      if (id === 'observation' && !(await store.allowLeave())) return
      const body = {
        ...data,
        experiment_id: store.experimentId,
      } as components['schemas']['ObservationInput']
      const record = unwrap(
        id === 'observation'
          ? await api().POST('/api/v1/observations', { body })
          : await api().PUT('/api/v1/observations/{identifier}', {
              params: { path: { identifier: store.observationId } },
              body,
            }),
      )
      await store.refresh()
      await store.switchObservation(record.id)
    } else if (id === 'field') {
      const body = {
        ...data,
        observation_id: store.observationId,
      } as components['schemas']['FieldInput']
      const record = unwrap(await api().POST('/api/v1/fields', { body }))
      store.fields.push(record)
      store.fieldId = record.id
    } else if (id === 'template')
      store.pending = unwrap(
        await api().POST('/api/v1/plot-templates', {
          body: data as components['schemas']['TemplateInput'],
        }),
      )
    else if (id === 'apply') {
      if (!(await store.allowLeave())) return
      store.collection = unwrap(
        await api().POST('/api/v1/plots:apply', {
          body: {
            source_observation_id: data.source_observation_id,
            target_observation_id: store.observationId,
          },
        }),
      )
      store.fields = unwrap(
        await api().GET('/api/v1/fields', {
          params: { query: { observation_id: store.observationId } },
        }),
      )
      store.fieldId = store.fields[0]?.id || ''
      store.dirty = false
    } else if (id === 'export') {
      const path = await window.yzpt.dialogs.save(data.format)
      if (!path) return
      unwrap(
        await api().POST('/api/v1/plots:export', {
          body: { path, observation_id: store.observationId, format: data.format },
        }),
      )
    } else if (id === 'autoLabel')
      unwrap(
        await api().POST('/api/v1/plots:auto-label', {
          body: { ...data, dataset_id: store.datasetId } as components['schemas']['AutoLabelInput'],
        }),
      )
    else if (id === 'render') {
      const record = store.activeDataset!
      const bands = String(data.bands).split(',').map(Number)
      if (
        ![1, 3].includes(bands.length) ||
        bands.some(
          (band) => !Number.isInteger(band) || band < 1 || band > (record.data.meta?.count || 0),
        )
      )
        throw new Error(t('bands'))
      unwrap(
        await api().PUT('/api/v1/datasets/{identifier}', {
          params: { path: { identifier: record.id } },
          body: { name: record.name, style: { ...record.data.style, ...data, bands } },
        }),
      )
      await store.refreshData()
    } else if (id === 'vectorStyle') store.vectorStyle = data as typeof store.vectorStyle
    else if (id === 'goto') store.mapAction('goto', [data.lon, data.lat])
    else if (id === 'sensor') {
      unwrap(
        await api().POST('/api/v1/sensors', { body: data as components['schemas']['SensorInput'] }),
      )
      await store.refresh()
    }
    store.dialog = null
  })
  saving.value = false
}
</script>
<template>
  <el-dialog
    :model-value="!!store.dialog"
    :title="title"
    width="610px"
    :close-on-click-modal="false"
    @close="store.dialog = null"
  >
    <template v-if="store.dialog === 'about'"
      ><div class="about-mark">Y</div>
      <h2>{{ t('app') }}</h2>
      <p>0.1.0 · M1–M3</p>
      <p>AGPL-3.0-only</p>
      <p>Electron · Vue 3 · FastAPI · OpenLayers</p></template
    >
    <div v-else-if="store.dialog === 'licenses'" class="license-list">
      <table class="task-table">
        <thead>
          <tr>
            <th>{{ t('name') }}</th>
            <th>{{ t('licenses') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in dependencies" :key="item.ecosystem + item.name">
            <td>{{ item.name }} {{ item.version }}</td>
            <td>{{ item.license }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <el-form v-else label-position="left" label-width="116px" @submit.prevent="submit">
      <div
        v-if="['observation', 'editObservation', 'field'].includes(store.dialog || '')"
        class="form-context"
      >
        <span>{{ t('projectLevel') }} · {{ store.workspace.project?.name }}</span>
        <span>{{ t('experiment') }} · {{ store.activeExperiment?.name }}</span>
      </div>
      <el-form-item v-if="store.dialog === 'template' && templates.length" :label="t('template')"
        ><el-select v-model="templateId"
          ><el-option
            v-for="item in templates"
            :key="item.id"
            :label="item.name"
            :value="item.id" /></el-select></el-form-item
      ><el-form-item
        v-for="field in fields"
        v-show="advanced || isCommon(field.key)"
        :key="field.key"
        :label="t(field.label)"
      >
        <el-autocomplete
          v-if="field.key === 'region_code'"
          v-model="values[field.key]"
          :aria-label="t(field.label)"
          :fetch-suggestions="suggestions"
          ><template #default="{ item }">{{ item.label }}</template></el-autocomplete
        ><el-input-number
          v-else-if="field.type === 'number'"
          v-model="values[field.key]"
          :aria-label="t(field.label)"
          :min="field.min"
          :max="field.max"
          :step="field.step || 1"
          controls-position="right"
        />
        <el-select
          v-else-if="field.type === 'select'"
          v-model="values[field.key]"
          :aria-label="t(field.label)"
          clearable
          ><el-option
            v-for="item in field.options"
            :key="item.value"
            :label="item.label"
            :value="item.value"
        /></el-select>
        <el-date-picker
          v-else-if="field.type === 'datetime'"
          v-model="values[field.key]"
          type="datetime"
          value-format="YYYY-MM-DDTHH:mm:ssZ"
          :aria-label="t(field.label)"
        />
        <div v-else-if="field.type === 'path'" class="path-field">
          <el-input v-model="values[field.key]" readonly :aria-label="t(field.label)" /><el-button
            @click="choosePath(field.key)"
            >{{ t('choose') }}</el-button
          >
        </div>
        <el-input
          v-else
          v-model="values[field.key]"
          :aria-label="t(field.label)"
          :type="field.type === 'json' ? 'textarea' : 'text'"
          :placeholder="field.key === 'code' ? t('automaticCode') : undefined"
          :autosize="field.type === 'json' ? { minRows: 2, maxRows: 5 } : false"
        />
      </el-form-item>
      <el-button v-if="commonFields[store.dialog || '']" text @click="advanced = !advanced">{{
        advanced ? t('collapseSettings') : t('advanced')
      }}</el-button>
      <el-button
        v-if="['observation', 'editObservation'].includes(store.dialog || '')"
        text
        @click="store.dialog = 'sensor'"
        >{{ t('sensor') }} +</el-button
      >
      <details v-if="Object.keys(inherited).length">
        <summary>{{ t('inherit') }}</summary>
        <pre class="json-details">{{ JSON.stringify(inherited, null, 2) }}</pre>
      </details>
    </el-form>
    <template #footer
      ><el-button @click="store.dialog = null">{{ t('cancel') }}</el-button
      ><el-button
        v-if="!['about', 'licenses'].includes(store.dialog || '')"
        type="primary"
        :loading="saving"
        @click="submit"
        >{{ store.dialog === 'autoLabel' ? t('run') : t('save') }}</el-button
      ></template
    >
  </el-dialog>
</template>
