import { defineStore } from 'pinia'
import { ref } from 'vue'

export type PhenotypeTab =
  'measure' | 'results' | 'analysis' | 'models' | 'pointcloud' | 'rasterRegression'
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
  const thematic = ref<MeasurementThematic | null>(null)
  function show(next: PhenotypeTab, id = '') {
    tab.value = next
    if (id) analysisId.value = id
  }
  return { tab, analysisId, thematic, show }
})
