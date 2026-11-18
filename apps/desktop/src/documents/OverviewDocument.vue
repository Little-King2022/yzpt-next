<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useWorkbench, dataValue, type RecordView } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { api, unwrap } from '../api/client'
import { t, format, type TextKey } from '../app/i18n'
import { formatDate, shortDate, daysBetween } from '../app/time'
import { thumbnail } from '../app/thumbnails'
import Icon from '../app/Icon.vue'
import { showContextMenu } from '../app/contextMenu'
import { useMetadataDraft } from '../app/metadataDraft'

const store = useWorkbench(),
  commands = useCommands()
type DesignField = {
  key: string
  label: TextKey
  type: 'text' | 'number'
  unit?: string
  min?: number
  max?: number
  step?: number
}
const sections: { title: TextKey; fields: DesignField[] }[] = [
  {
    title: 'basic',
    fields: [
      { key: 'crop', label: 'crop', type: 'text' },
      { key: 'variety_desc', label: 'varietyDesc', type: 'text' },
      { key: 'field_count', label: 'fieldCount', type: 'number', min: 1, max: 99 },
      { key: 'plant_density', label: 'density', type: 'number', unit: '株/m²', min: 0 },
      {
        key: 'plot_size.width_m',
        label: 'plotWidth',
        type: 'number',
        unit: 'm',
        min: 0,
        step: 0.1,
      },
      {
        key: 'plot_size.height_m',
        label: 'plotLength',
        type: 'number',
        unit: 'm',
        min: 0,
        step: 0.1,
      },
    ],
  },
  {
    title: 'soil',
    fields: [
      { key: 'soil.type', label: 'soilType', type: 'text' },
      { key: 'soil.ph', label: 'soilPh', type: 'number', min: 0, max: 14, step: 0.1 },
    ],
  },
  {
    title: 'climate',
    fields: [
      {
        key: 'climate.temperature_c',
        label: 'temperature',
        type: 'number',
        unit: '℃',
        min: -80,
        max: 80,
        step: 0.1,
      },
      {
        key: 'climate.precipitation_mm',
        label: 'precipitation',
        type: 'number',
        unit: 'mm',
        min: 0,
      },
    ],
  },
  {
    title: 'fertilization',
    fields: [
      {
        key: 'fertilization.nitrogen_kg_ha',
        label: 'nitrogenDose',
        type: 'number',
        unit: 'kg/hm²',
        min: 0,
      },
      {
        key: 'fertilization.phosphorus_kg_ha',
        label: 'phosphorusDose',
        type: 'number',
        unit: 'kg/hm²',
        min: 0,
      },
      {
        key: 'fertilization.potassium_kg_ha',
        label: 'potassiumDose',
        type: 'number',
        unit: 'kg/hm²',
        min: 0,
      },
    ],
  },
  {
    title: 'irrigation',
    fields: [
      { key: 'irrigation.method', label: 'irrigationMethod', type: 'text' },
      { key: 'irrigation.depth_mm', label: 'irrigationDepth', type: 'number', unit: 'mm', min: 0 },
    ],
  },
]
const design = reactive<Record<string, string | number | undefined>>({}),
  name = ref(''),
  saving = ref(false)
const experiment = computed(() => store.activeExperiment)
const observations = computed(() => store.experimentObservations)
const sensorName = (record: RecordView) =>
  store.sensors.find((item) => item.id === dataValue(record, 'sensor_profile_id'))?.name || '—'
const firstDate = computed(() => dataValue(observations.value[0], 'observed_at'))
const lastDate = computed(() => dataValue(observations.value.at(-1), 'observed_at'))
const plotCount = computed(() =>
  Math.max(0, ...observations.value.map((item) => store.stats[item.id]?.plots || 0)),
)
const rasterCount = computed(() =>
  observations.value.reduce((sum, item) => sum + (store.stats[item.id]?.rasters || 0), 0),
)
function observationMenu(event: MouseEvent, record: RecordView) {
  showContextMenu(
    event,
    [
      { label: t('open'), icon: 'open', run: () => store.openObservation(record.id) },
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
      { label: t('open'), icon: 'open', run: () => store.selectExperiment(record.id) },
      {
        label: t('newObservation'),
        icon: 'camera_add',
        run: async () => {
          await store.selectExperiment(record.id)
          if (store.experimentId === record.id) store.dialog = 'observation'
        },
      },
      {
        label: t('deleteExperiment'),
        icon: 'delete',
        danger: true,
        divided: true,
        run: () => store.confirmDelete('experiment', record),
      },
    ],
    record.name,
  )
}
function read(record: RecordView) {
  const fields: typeof design = {}
  for (const field of sections.flatMap((section) => section.fields)) {
    const [head, tail] = field.key.split('.')
    const value = tail
      ? (record.data[head] as Record<string, unknown> | undefined)?.[tail]
      : record.data[head]
    fields[field.key] =
      value === null || value === undefined ? undefined : (value as string | number)
  }
  return { name: record.name, fields }
}
const draft = useMetadataDraft('experiment', () => experiment.value,
  () => ({ name: name.value, fields: { ...design } }),
  (value) => {
    for (const key of Object.keys(design)) delete design[key]
    Object.assign(design, value.fields)
    name.value = value.name
  }, read)
const { dirty, conflict } = draft
async function saveDesign() {
  const record = experiment.value
  if (!record || conflict.value) return
  const [key, submitted] = draft.capture()
  saving.value = true
  await store.perform(async () => {
    const body: Record<string, any> = {
      name: name.value.trim() || record.name,
      code: record.code,
      crop: record.data.crop ?? '',
      variety_desc: record.data.variety_desc ?? '',
      field_count: record.data.field_count ?? 1,
      plant_density: record.data.plant_density ?? null,
      soil: { ...(record.data.soil as object) },
      climate: { ...(record.data.climate as object) },
      fertilization: { ...(record.data.fertilization as object) },
      irrigation: { ...(record.data.irrigation as object) },
      plot_size: { ...(record.data.plot_size as object) },
      params_override: record.data.params_override ?? {},
    }
    for (const field of sections.flatMap((section) => section.fields)) {
      const raw = design[field.key]
      const value = raw === '' || raw === undefined ? undefined : raw
      const [head, tail] = field.key.split('.')
      if (tail) {
        if (value === undefined) delete body[head][tail]
        else body[head][tail] = value
      } else if (head === 'plant_density') body[head] = value ?? null
      else if (head === 'field_count') body[head] = value ?? 1
      else body[head] = value ?? ''
    }
    const updated = unwrap(
      await api().PUT('/api/v1/experiments/{identifier}', {
        params: { path: { identifier: record.id } },
        headers: { 'If-Match': draft.revision.value },
        body: body as never,
      }),
    )
    draft.saved(key, submitted, updated)
    await store.refreshHierarchy()
    ElMessage.success(`${t('saved')}「${updated.name}」`)
  })
  saving.value = false
}
const projectStats = computed(() => ({
  observations: store.observations.length,
  plots: Object.values(store.stats).reduce((sum, item) => sum + item.plots, 0),
  rasters: Object.values(store.stats).reduce((sum, item) => sum + item.rasters, 0),
}))
const experimentSummary = (record: RecordView) => {
  const items = store.observations.filter((item) => item.parent_id === record.id)
  const dates = items.map((item) => String(dataValue(item, 'observed_at'))).sort()
  return {
    count: items.length,
    plots: Math.max(0, ...items.map((item) => store.stats[item.id]?.plots || 0)),
    first: dates[0],
    last: dates.at(-1),
  }
}
</script>
<template>
  <div class="document overview">
    <!-- Experiment overview -->
    <template v-if="experiment">
      <header class="doc-header">
        <div class="doc-heading">
          <div class="doc-kicker">
            <Icon name="beaker" :size="14" />{{ t('experiment') }}
            <span class="chip mono">{{ experiment.code }}</span>
            <span v-if="experiment.data.crop" class="chip">{{ experiment.data.crop }}</span>
          </div>
          <h1>{{ experiment.name }}</h1>
        </div>
        <div class="doc-actions">
          <button class="button" @click="commands.execute('experiment.delete')">
            <Icon name="delete" :size="16" />{{ t('remove') }}
          </button>
          <button class="button primary" @click="commands.execute('observation.new')">
            <Icon name="camera_add" :size="16" />{{ t('newObservation') }}
          </button>
        </div>
      </header>
      <div class="kpi-row">
        <div class="kpi">
          <span>{{ t('observations') }}</span
          ><strong>{{ observations.length }}</strong>
        </div>
        <div class="kpi">
          <span>{{ t('plot') }}</span
          ><strong>{{ plotCount }}</strong>
        </div>
        <div class="kpi">
          <span>{{ t('imagery') }}</span
          ><strong>{{ rasterCount }}</strong>
        </div>
        <div class="kpi">
          <span>{{ t('timeline') }}</span>
          <strong v-if="observations.length"
            >{{ shortDate(firstDate) }} → {{ shortDate(lastDate) }}</strong
          ><strong v-else>—</strong>
        </div>
      </div>

      <section class="doc-section">
        <h2>{{ t('timeline') }}</h2>
        <div v-if="!observations.length" class="empty-card">
          <Icon name="camera" :size="32" />
          <strong>{{ t('emptyObservations') }}</strong>
          <button class="button primary" @click="commands.execute('observation.new')">
            <Icon name="camera_add" :size="16" />{{ t('newObservation') }}
          </button>
        </div>
        <template v-else>
          <div
            class="card-grid observation-timeline"
            :class="{ 'has-axis': observations.length > 1 }"
          >
            <div
              v-for="(record, index) in observations"
              :key="record.id"
              class="observation-timeline-entry"
            >
              <div
                v-if="observations.length > 1"
                class="timeline-axis"
                :class="{ first: index === 0, last: index === observations.length - 1 }"
              >
                <div class="timeline-line" />
                <button
                  class="timeline-dot"
                  :class="{ active: record.id === store.observationId }"
                  :title="`${formatDate(dataValue(record, 'observed_at'))} ${record.name}`"
                  :aria-label="record.name"
                  @click="store.perform(() => store.openObservation(record.id))"
                >
                  <i /><span>{{ shortDate(dataValue(record, 'observed_at')) }}</span>
                </button>
              </div>
              <button
                class="observation-card"
                :class="{ active: record.id === store.observationId }"
                @click="store.perform(() => store.openObservation(record.id))"
                @contextmenu="observationMenu($event, record)"
              >
                <div class="card-thumb">
                  <img
                    v-if="thumbnail(store.stats[record.id]?.thumbnail_dataset_id)"
                    :src="thumbnail(store.stats[record.id]?.thumbnail_dataset_id)"
                    :alt="record.name"
                  />
                  <Icon v-else name="image" :size="28" />
                  <span class="card-day mono">{{
                    format(
                      'daysAfter',
                      (daysBetween(firstDate, dataValue(record, 'observed_at')) || 0) + 1,
                    )
                  }}</span>
                </div>
                <div class="card-body">
                  <div class="card-title">
                    <strong>{{ record.name }}</strong>
                    <span class="mono muted">{{ record.code }}</span>
                  </div>
                  <div class="card-meta">
                    <span>{{ formatDate(dataValue(record, 'observed_at')) }}</span>
                    <span>{{ sensorName(record) }}</span>
                  </div>
                  <div class="card-chips">
                    <span class="chip" :class="{ off: !store.stats[record.id]?.rasters }">
                      <Icon name="image" :size="12" />{{ store.stats[record.id]?.rasters || 0 }}
                    </span>
                    <span class="chip" :class="{ off: !store.stats[record.id]?.plots }">
                      <Icon name="grid_dots" :size="12" />{{ store.stats[record.id]?.plots || 0 }}
                    </span>
                  </div>
                </div>
              </button>
            </div>
            <button class="observation-card add" @click="commands.execute('observation.new')">
              <Icon name="add" :size="22" /><span>{{ t('newObservation') }}</span>
            </button>
          </div>
        </template>
      </section>

      <section class="doc-section">
        <div class="section-head">
          <h2>{{ t('trialDesign') }}</h2>
          <div v-if="dirty" class="button-row">
            <span v-if="conflict" role="status">{{ t('metadataConflict') }}</span>
            <button class="button" :disabled="saving" @click="draft.reset()">{{ t('reset') }}</button>
            <button class="button primary" :disabled="saving || conflict" @click="saveDesign">
              {{ t('save') }}
            </button>
          </div>
        </div>
        <div class="design-grid">
          <fieldset v-for="section in sections" :key="section.title" class="design-card">
            <legend>{{ t(section.title) }}</legend>
            <label v-if="section.title === 'basic'" class="design-field">
              <span>{{ t('name') }}</span>
              <el-input v-model="name" :aria-label="t('name')" />
            </label>
            <label v-for="field in section.fields" :key="field.key" class="design-field">
              <span>{{ t(field.label) }}</span>
              <el-input-number
                v-if="field.type === 'number'"
                v-model="design[field.key] as number | undefined"
                :aria-label="t(field.label)"
                :min="field.min"
                :max="field.max"
                :step="field.step || 1"
                :value-on-clear="null"
                controls-position="right"
              />
              <el-input
                v-else
                v-model="design[field.key] as string | undefined"
                :aria-label="t(field.label)"
              />
              <small v-if="field.unit" class="unit">{{ field.unit }}</small>
            </label>
          </fieldset>
        </div>
      </section>
    </template>

    <!-- Project overview -->
    <template v-else-if="store.workspace.project">
      <header class="doc-header">
        <div class="doc-heading">
          <div class="doc-kicker">
            <Icon name="folder_open" :size="14" />{{ t('project') }}
            <span class="chip mono">{{ store.workspace.project.code }}</span>
            <span class="chip mono">{{ dataValue(store.workspace.project, 'region_code') }}</span>
          </div>
          <h1>{{ store.workspace.project.name }}</h1>
        </div>
        <div class="doc-actions">
          <button class="button primary" @click="commands.execute('experiment.new')">
            <Icon name="beaker" :size="16" />{{ t('newExperiment') }}
          </button>
        </div>
      </header>
      <div class="kpi-row">
        <div class="kpi">
          <span>{{ t('experiments') }}</span
          ><strong>{{ store.experiments.length }}</strong>
        </div>
        <div class="kpi">
          <span>{{ t('observations') }}</span
          ><strong>{{ projectStats.observations }}</strong>
        </div>
        <div class="kpi">
          <span>{{ t('plot') }}</span
          ><strong>{{ projectStats.plots }}</strong>
        </div>
        <div class="kpi">
          <span>{{ t('imagery') }}</span
          ><strong>{{ projectStats.rasters }}</strong>
        </div>
      </div>
      <section class="doc-section">
        <h2>{{ t('experiments') }}</h2>
        <div v-if="!store.experiments.length" class="empty-card">
          <Icon name="beaker" :size="32" />
          <strong>{{ t('emptyExperiments') }}</strong>
          <button class="button primary" @click="commands.execute('experiment.new')">
            <Icon name="beaker" :size="16" />{{ t('newExperiment') }}
          </button>
        </div>
        <div v-else class="card-grid">
          <button
            v-for="record in store.experiments"
            :key="record.id"
            class="experiment-card"
            @click="store.perform(() => store.selectExperiment(record.id))"
            @contextmenu="experimentMenu($event, record)"
          >
            <div class="card-title">
              <Icon name="beaker" :size="18" />
              <strong>{{ record.name }}</strong>
              <span class="mono muted">{{ record.code }}</span>
            </div>
            <div class="card-meta">
              <span>{{ record.data.crop || '—' }}</span>
              <span v-if="experimentSummary(record).first"
                >{{ shortDate(experimentSummary(record).first) }} →
                {{ shortDate(experimentSummary(record).last) }}</span
              >
            </div>
            <div class="card-chips">
              <span class="chip"
                ><Icon name="camera" :size="12" />{{ experimentSummary(record).count }}</span
              >
              <span class="chip"
                ><Icon name="grid_dots" :size="12" />{{ experimentSummary(record).plots }}</span
              >
            </div>
          </button>
          <button class="experiment-card add" @click="commands.execute('experiment.new')">
            <Icon name="add" :size="22" /><span>{{ t('newExperiment') }}</span>
          </button>
        </div>
      </section>
    </template>
  </div>
</template>
