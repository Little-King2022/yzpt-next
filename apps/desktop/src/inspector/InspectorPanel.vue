<script setup lang="ts">
import { computed } from 'vue'
import { useWorkbench, dataValue } from '../stores/workbench'
import { t, format, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import ObservationInspector from './ObservationInspector.vue'
import LayerInspector from './LayerInspector.vue'
import PlotCropInspector from './PlotCropInspector.vue'
import PlotInspector from './PlotInspector.vue'
import PlotLayerInspector from './PlotLayerInspector.vue'
import PendingInspector from './PendingInspector.vue'
import GridInspector from './GridInspector.vue'

const store = useWorkbench()
const heading = computed<{ icon: string; title: TextKey }>(() => {
  switch (store.inspectorView) {
    case 'grid':
      return { icon: 'grid_dots', title: 'gridPlots' }
    case 'pending':
      return { icon: 'sparkle', title: 'candidates' }
    case 'plots':
      return { icon: 'grid_dots', title: 'plot' }
    case 'plotLayer':
      return { icon: 'paint_brush', title: 'style' }
    case 'layer':
      return { icon: 'image', title: 'layerProperties' }
    case 'plotCrop':
      return { icon: 'image', title: 'plotCrop' }
    case 'observation':
      return { icon: 'camera', title: 'observation' }
    case 'experiment':
      return { icon: 'beaker', title: 'experiment' }
    default:
      return { icon: 'folder_open', title: 'project' }
  }
})
</script>
<template>
  <div class="inspector-panel">
    <header class="pane-header">
      <span><Icon :name="heading.icon" :size="14" />{{ t(heading.title) }}</span>
      <button
        v-if="
          store.inspectorFocus !== 'auto' &&
          ['layer', 'plotCrop', 'plotLayer'].includes(store.inspectorView)
        "
        class="icon-button"
        :title="t('close')"
        :aria-label="t('close')"
        @click="store.inspectorFocus = 'auto'"
      >
        <Icon name="dismiss" :size="14" />
      </button>
    </header>
    <div class="inspector-body">
      <GridInspector v-if="store.inspectorView === 'grid'" />
      <PendingInspector v-else-if="store.inspectorView === 'pending'" />
      <PlotInspector v-else-if="store.inspectorView === 'plots'" />
      <PlotLayerInspector v-else-if="store.inspectorView === 'plotLayer'" />
      <LayerInspector v-else-if="store.inspectorView === 'layer'" />
      <PlotCropInspector v-else-if="store.inspectorView === 'plotCrop'" />
      <ObservationInspector v-else-if="store.inspectorView === 'observation'" />
      <section
        v-else-if="store.inspectorView === 'experiment' && store.activeExperiment"
        class="inspector-section"
      >
        <h3>{{ store.activeExperiment.name }}</h3>
        <dl class="property-list">
          <dt>{{ t('code') }}</dt>
          <dd class="mono">{{ store.activeExperiment.code }}</dd>
          <dt>{{ t('crop') }}</dt>
          <dd>{{ dataValue(store.activeExperiment, 'crop') || '—' }}</dd>
          <dt>{{ t('varietyDesc') }}</dt>
          <dd>{{ dataValue(store.activeExperiment, 'variety_desc') || '—' }}</dd>
          <dt>{{ t('observations') }}</dt>
          <dd>{{ format('countObservations', store.experimentObservations.length) }}</dd>
        </dl>
      </section>
      <section v-else-if="store.workspace.project" class="inspector-section">
        <h3>{{ store.workspace.project.name }}</h3>
        <dl class="property-list">
          <dt>{{ t('code') }}</dt>
          <dd class="mono">{{ store.workspace.project.code }}</dd>
          <dt>{{ t('regionCode') }}</dt>
          <dd class="mono">{{ dataValue(store.workspace.project, 'region_code') }}</dd>
          <dt>{{ t('path') }}</dt>
          <dd class="mono small">{{ store.workspace.path }}</dd>
        </dl>
      </section>
    </div>
  </div>
</template>
