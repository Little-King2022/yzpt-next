<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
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
const body = ref<HTMLElement>()
const tabId = useId()
let tabResizeObserver: ResizeObserver | undefined
function revealSelectedTab() {
  const strip = tabStrip.value
  const selected = strip?.querySelector<HTMLElement>('[aria-selected="true"]')
  if (!strip || !selected) return
  const top = selected.getBoundingClientRect().top - strip.getBoundingClientRect().top + strip.scrollTop
  if (top < strip.scrollTop) strip.scrollTop = top
  else if (top + selected.offsetHeight > strip.scrollTop + strip.clientHeight)
    strip.scrollTop = top + selected.offsetHeight - strip.clientHeight
}
async function navigateTabs(event: KeyboardEvent) {
  const index = tabs.findIndex((tab) => tab.id === view.tab)
  const next = event.key === 'ArrowDown' ? (index + 1) % tabs.length
    : event.key === 'ArrowUp' ? (index + tabs.length - 1) % tabs.length
      : event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : -1
  if (next < 0) return
  event.preventDefault()
  view.show(tabs[next].id)
  await nextTick()
  tabStrip.value?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus({ preventScroll: true })
}
onMounted(() => {
  tabResizeObserver = new ResizeObserver(revealSelectedTab)
  if (tabStrip.value) tabResizeObserver.observe(tabStrip.value)
  revealSelectedTab()
})
onBeforeUnmount(() => tabResizeObserver?.disconnect())
async function refresh() {
  await Promise.all([data.refresh(), data.loadDatasets()])
}
watch(
  () => [view.tab, view.analysisId, workbench.experimentId],
  async () => {
    await nextTick()
    if (body.value) body.value.scrollTop = 0
    revealSelectedTab()
  },
)
const tabs = [
  { id: 'trialDesign' as const, label: wf.design, icon: 'grid' },
  { id: 'measure' as const, label: pt('measure'), icon: 'beaker' },
  { id: 'height' as const, label: pt('plantHeight'), icon: 'ruler' },
  { id: 'workflowQc' as const, label: wf.qc, icon: 'task_list_square_ltr' },
  { id: 'selection' as const, label: wf.selection, icon: 'leaf_two' },
  { id: 'models' as const, label: pt('modelAnalysis'), icon: 'cube' },
  { id: 'pointcloud' as const, label: pt('pointcloudAnalysis'), icon: 'grid_dots' },
  { id: 'results' as const, label: pt('results'), icon: 'table' },
  { id: 'analysis' as const, label: pt('analysis'), icon: 'arrow_sort' },
  { id: 'rasterRegression' as const, label: pt('rasterRegression'), icon: 'data_area' },
]
</script>
<template>
  <main class="phenotype-document" :class="{ 'ph-navigation-collapsed': view.navigationCollapsed }" :aria-label="pt('title')" :aria-busy="data.loading">
    <div class="ph-tab-navigation">
      <nav
        :id="`${tabId}-navigation`"
        ref="tabStrip"
        class="ph-tabs"
        role="tablist"
        aria-orientation="vertical"
        :aria-label="pt('title')"
        @keydown="navigateTabs"
      >
        <button
          v-for="tab in tabs"
          :id="`${tabId}-${tab.id}`"
          :key="tab.id"
          type="button"
          role="tab"
          :aria-label="tab.label"
          :title="view.navigationCollapsed ? tab.label : undefined"
          :aria-controls="`${tabId}-panel`"
          :aria-selected="view.tab === tab.id"
          :tabindex="view.tab === tab.id ? 0 : -1"
          :class="{ active: view.tab === tab.id }"
          @click="view.tab === tab.id || view.show(tab.id)"
        >
          <Icon :name="tab.icon" :size="15" /><span v-if="!view.navigationCollapsed" class="ph-tab-label">{{ tab.label }}</span>
        </button>
      </nav>
      <div class="ph-nav-actions">
        <button
          type="button"
          class="ph-nav-refresh"
          :disabled="data.loading"
          :aria-label="pt('refresh')"
          :title="pt('refresh')"
          @click="workbench.perform(refresh)"
        ><Icon name="arrow_clockwise" :size="16" /></button>
        <button
          type="button"
          class="ph-nav-toggle"
          :aria-expanded="!view.navigationCollapsed"
          :aria-controls="`${tabId}-navigation`"
          :aria-label="pt(view.navigationCollapsed ? 'expandNavigation' : 'collapseNavigation')"
          :title="pt(view.navigationCollapsed ? 'expandNavigation' : 'collapseNavigation')"
          @click="view.navigationCollapsed = !view.navigationCollapsed"
        ><Icon :name="view.navigationCollapsed ? 'panel_left' : 'panel_left_contract'" :size="16" /></button>
      </div>
    </div>
    <div
      :id="`${tabId}-panel`"
      ref="body"
      class="ph-body"
      :class="{ 'ph-results-body': view.tab === 'results' && !view.evidence }"
      role="tabpanel"
      :aria-labelledby="`${tabId}-${view.tab}`"
      tabindex="0"
    >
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
