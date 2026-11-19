<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import Icon from '../app/Icon.vue'
import { useWorkbench } from '../stores/workbench'
import { usePhenotypeView } from './state'
import { usePhenotyping } from './data'
import { pt } from './zh-CN'
import CalculatePanel from './CalculatePanel.vue'
import HeightPanel from './HeightPanel.vue'
import ResultsPanel from './ResultsPanel.vue'
import AnalysisPanel from './AnalysisPanel.vue'
import LegacyModelsPanel from './LegacyModelsPanel.vue'
import PointCloudPanel from './PointCloudPanel.vue'
import RasterRegressionPanel from './RasterRegressionPanel.vue'
import TrialDesignPanel from './TrialDesignPanel.vue'
import WorkflowQualityPanel from './WorkflowQualityPanel.vue'
import SelectionPanel from './SelectionPanel.vue'
import { wf } from './workflow-i18n'
import './phenotyping.css'

const workbench = useWorkbench(),
  view = usePhenotypeView(),
  data = usePhenotyping()
const tabStrip = ref<HTMLElement>()
async function refresh() {
  await Promise.all([data.refresh(), data.loadDatasets()])
}
watch(
  () => view.tab,
  async () => {
    await nextTick()
    const strip = tabStrip.value
    const selected = strip?.querySelector<HTMLElement>('[aria-selected="true"]')
    if (!strip || !selected) return
    const left =
      selected.getBoundingClientRect().left - strip.getBoundingClientRect().left + strip.scrollLeft
    if (left < strip.scrollLeft) strip.scrollLeft = left
    else if (left + selected.offsetWidth > strip.scrollLeft + strip.clientWidth)
      strip.scrollLeft = left + selected.offsetWidth - strip.clientWidth
  },
)
const tabs = [
  { id: 'trialDesign' as const, label: wf.design, icon: 'grid_dots' },
  { id: 'measure' as const, label: pt('measure'), icon: 'beaker' },
  { id: 'height' as const, label: pt('plantHeight'), icon: 'data_area' },
  { id: 'workflowQc' as const, label: wf.qc, icon: 'task_list_square_ltr' },
  { id: 'selection' as const, label: wf.selection, icon: 'leaf_two' },
  { id: 'models' as const, label: pt('modelAnalysis'), icon: 'cube' },
  { id: 'pointcloud' as const, label: pt('pointcloudAnalysis'), icon: 'grid_dots' },
  { id: 'results' as const, label: pt('results'), icon: 'table' },
  { id: 'analysis' as const, label: pt('analysis'), icon: 'data_area' },
  { id: 'rasterRegression' as const, label: pt('rasterRegression'), icon: 'data_area' },
]
const context = computed(
  () => workbench.activeExperiment?.name || workbench.workspace.project?.name || '',
)
</script>
<template>
  <main class="phenotype-document" :aria-label="pt('title')" :aria-busy="data.loading">
    <header class="ph-header">
      <span class="ph-title-mark"><Icon name="leaf_two" :size="23" /></span>
      <div>
        <h1>{{ pt('title') }}</h1>
        <div class="ph-subtitle">
          <span>{{ context }}</span
          ><template v-if="['models', 'pointcloud', 'rasterRegression'].includes(view.tab) && workbench.activeObservation">
            <span>/</span><span>{{ workbench.activeObservation.name }}</span>
          </template>
        </div>
      </div>
      <div class="ph-header-actions">
        <button
          class="button small"
          :disabled="data.loading"
          @click="workbench.perform(refresh)"
        >
          <Icon name="arrow_clockwise" :size="14" />{{ pt('refresh') }}
        </button>
      </div>
    </header>
    <nav ref="tabStrip" class="ph-tabs" role="tablist" :aria-label="pt('title')">
      <button
        v-for="tab in tabs"
        :key="tab.id"
        role="tab"
        :aria-selected="view.tab === tab.id"
        :class="{ active: view.tab === tab.id }"
        @click="view.tab === tab.id || view.show(tab.id)"
      >
        <Icon :name="tab.icon" :size="15" />{{ tab.label
        }}<span v-if="tab.id === 'results' && data.measurements.length" class="ph-count">{{
          data.measurements.length
        }}</span>
      </button>
    </nav>
    <div class="ph-body">
      <KeepAlive>
        <CalculatePanel v-if="view.tab === 'measure'" /><HeightPanel v-else-if="view.tab === 'height'" /><ResultsPanel
          v-else-if="view.tab === 'results'"
        /><LegacyModelsPanel v-else-if="view.tab === 'models'" /><PointCloudPanel
          v-else-if="view.tab === 'pointcloud'"
          :observation-id="workbench.observationId"
          :workspace-path="workbench.workspace.path || undefined"
          :result-id="view.analysisId || undefined"
        /><RasterRegressionPanel
          v-else-if="view.tab === 'rasterRegression'"
          :result-id="view.analysisId || undefined"
        /><TrialDesignPanel v-else-if="view.tab === 'trialDesign'" />
        <WorkflowQualityPanel v-else-if="view.tab === 'workflowQc'" />
        <SelectionPanel v-else-if="view.tab === 'selection'" />
        <AnalysisPanel v-else />
      </KeepAlive>
    </div>
  </main>
</template>
