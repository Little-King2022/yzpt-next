<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { useWorkbench, type RecordView } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { formatDate } from '../app/time'
const store = useWorkbench(),
  tab = ref('tree')
async function toggleLayer(record: RecordView) {
  unwrap(
    await api().PUT('/api/v1/datasets/{identifier}', {
      params: { path: { identifier: record.id } },
      body: {
        name: record.name,
        style: { ...record.data.style, visible: record.data.style?.visible === false },
      },
    }),
  )
  await store.refreshData()
}
async function moveLayer(record: RecordView, delta: number) {
  const items = store.datasets.slice(),
    index = items.findIndex((item) => item.id === record.id),
    target = index + delta
  if (target < 0 || target >= items.length) return
  items.splice(target, 0, items.splice(index, 1)[0])
  for (let position = 0; position < items.length; position++) {
    const item = items[position]
    unwrap(
      await api().PUT('/api/v1/datasets/{identifier}', {
        params: { path: { identifier: item.id } },
        body: { name: item.name, style: { ...item.data.style, order: items.length - position } },
      }),
    )
  }
  await store.refreshData()
}
async function remove(record: RecordView) {
  try {
    await ElMessageBox.confirm(`${t('deleteConfirm')}「${record.name}」？`, t('confirm'), {
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
    })
  } catch {
    return
  }
  unwrap(
    await api().DELETE('/api/v1/datasets/{identifier}', {
      params: { path: { identifier: record.id } },
    }),
  )
  if (store.datasetId === record.id) store.datasetId = ''
  await store.refreshData()
}
</script>
<template>
  <div class="workspace-panel">
    <div class="panel-tabs">
      <button
        v-for="id in ['tree', 'layers', 'catalog'] as const"
        :key="id"
        :class="{ active: tab === id }"
        @click="tab = id"
      >
        {{ t(id) }}
      </button>
    </div>
    <div v-if="!store.workspace.path" class="panel-empty">
      <Icon name="folder" :size="36" /><span>{{ t('emptyProject') }}</span
      ><button class="primary" @click="store.dialog = 'project'">{{ t('newProject') }}</button>
    </div>
    <div v-else-if="tab === 'tree'" class="project-tree">
      <button class="project-root" @click="store.perform(() => store.selectExperiment(''))">
        <Icon name="folder_open" /><small>{{ t('projectLevel') }}</small
        >{{ store.workspace.project?.name }}
      </button>
      <div v-for="experiment in store.experiments" :key="experiment.id" class="experiment-node">
        <button
          :class="{ active: store.experimentId === experiment.id }"
          @click="store.perform(() => store.selectExperiment(experiment.id))"
        >
          <Icon name="beaker" :size="18" /><small>{{ t('experiment') }}</small
          ><span>{{ experiment.name }}</span
          ><small>{{ experiment.code }}</small></button
        ><template
          v-for="observation in store.observations.filter(
            (item) => item.parent_id === experiment.id,
          )"
          :key="observation.id"
        >
          <button
            class="observation-node"
            :class="{ active: store.observationId === observation.id }"
            @click="store.perform(() => store.switchObservation(observation.id))"
          >
            <Icon name="camera" :size="16" /><small>{{ t('observation') }}</small
            ><span>{{ observation.name }}</span
            ><small>{{ observation.code }}</small>
          </button>
          <div v-if="store.observationId === observation.id" class="observation-layers">
            <button
              v-for="layer in store.datasets"
              :key="layer.id"
              :class="{ active: store.datasetId === layer.id }"
              @click="store.datasetId = layer.id"
            >
              <Icon name="image" :size="14" /><small>{{ t('layer') }}</small
              ><span>{{ layer.name }}</span>
            </button>
            <button
              v-if="!store.datasets.length"
              @click="store.perform(() => store.importData('raster'))"
            >
              <Icon name="add" :size="14" />{{ t('importRaster') }}
            </button>
          </div>
        </template>
      </div>
      <button v-if="store.experimentId" class="tree-add" @click="store.dialog = 'observation'">
        <Icon name="camera_add" :size="16" />{{ t('newObservation') }}
      </button>
      <button class="tree-add" @click="store.dialog = 'experiment'">
        <Icon name="add" :size="16" />{{ t('newExperiment') }}
      </button>
    </div>
    <div v-else class="layer-list">
      <div v-if="!store.datasets.length" class="panel-empty">
        <Icon name="database" :size="32" /><span>{{ t('emptyData') }}</span
        ><button
          class="primary"
          :disabled="!store.observationId"
          @click="store.perform(() => store.importData('raster'))"
        >
          {{ t('importRaster') }}
        </button>
      </div>
      <div
        v-for="record in store.datasets"
        :key="record.id"
        class="layer-row"
        :class="{ active: store.datasetId === record.id }"
      >
        <input
          v-if="record.data.kind === 'raster'"
          type="checkbox"
          :checked="record.data.style?.visible !== false"
          :aria-label="record.name"
          @change="store.perform(() => toggleLayer(record))"
        /><button class="layer-name" @click="store.datasetId = record.id">
          <Icon :name="record.data.kind === 'raster' ? 'image' : 'table'" :size="18" /><span>{{
            record.name
          }}</span></button
        ><button
          class="icon-button"
          :title="t('layerUp')"
          :aria-label="t('layerUp')"
          @click="store.perform(() => moveLayer(record, -1))"
        >
          <Icon name="chevron_up" :size="12" /></button
        ><button
          class="icon-button"
          :title="t('layerDown')"
          :aria-label="t('layerDown')"
          @click="store.perform(() => moveLayer(record, 1))"
        >
          <Icon name="chevron_down" :size="12" /></button
        ><button
          class="icon-button"
          :title="t('remove')"
          :aria-label="t('remove')"
          @click="store.perform(() => remove(record))"
        >
          <Icon name="dismiss" :size="14" />
        </button>
      </div>
      <div v-if="store.observationId" class="plot-layer">
        <Icon name="grid" />{{ t('plot')
        }}<span class="badge">{{ store.collection.features.length }}</span>
      </div>
    </div>
    <div v-if="store.observationId" class="panel-bottom">
      <label>{{ t('currentObservation') }}</label
      ><strong>{{ store.activeObservation?.name }}</strong
      ><small>{{ formatDate(store.activeObservation?.data.observed_at) }}</small>
    </div>
  </div>
</template>
