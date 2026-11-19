import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import type { components } from '../api/schema'

export type PhenotypeTab =
  'measure' | 'results' | 'analysis' | 'models' | 'pointcloud' | 'rasterRegression' |
  'trialDesign' | 'workflowQc' | 'selection' | 'height'
export interface MeasurementThematic {
  observationId: string
  trait: string
  label: string
  unit: string
  values: Record<string, number | string | null>
}

export const usePhenotypeView = defineStore('phenotype-view', () => {
  const tab = ref<PhenotypeTab>('measure')
  const analysisId = ref('')
  const reportId = ref('')
  const referenceType = ref('')
  const evidence = ref<{
    rows: components['schemas']['MeasurementView'][]
    jobId: string
    files: string[]
    sourceUnavailable: boolean
      plotSnapshot: components['schemas']['PlotCollection'] | null
  } | null>(null)
  const thematic = ref<MeasurementThematic | null>(null)
  function show(next: PhenotypeTab, id = '') {
    tab.value = next
    analysisId.value = id
    reportId.value = ''
    referenceType.value = ''
    evidence.value = null
  }
  const workbench = useWorkbench()
  watch(
    () => workbench.workspace,
    () => {
      show('measure')
      thematic.value = null
    },
    { flush: 'sync' },
  )
  return { tab, analysisId, reportId, referenceType, evidence, thematic, show }
})
