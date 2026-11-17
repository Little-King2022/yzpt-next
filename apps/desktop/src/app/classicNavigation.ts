import { nextTick } from 'vue'
import { useWorkbench, type DocumentType } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t } from './i18n'

const pages = new Set<DocumentType>([
  'overview',
  'map',
  'attributes',
  'tasks',
  'catalog',
  'table',
  'phenotyping',
])
export interface ClassicTarget {
  page: string
  workspaceId?: string
  experimentId?: string
  observationId?: string
  datasetId?: string
}

/** Navigation is user initiated; all targets are resolved against fresh shared domain records. */
export async function openClassicPage(target: ClassicTarget): Promise<boolean> {
  const store = useWorkbench()
  const workspace = store.workspace
  const invalid = () => {
    throw new Error(t('classicTargetUnavailable'))
  }
  if (!workspace.path || !pages.has(target.page as DocumentType)) return invalid()
  if (target.workspaceId && target.workspaceId !== workspace.project?.id) return invalid()
  await store.refreshHierarchy()
  if (store.workspace !== workspace) return invalid()
  let observationId = target.observationId || ''
  let experimentId = target.experimentId || ''
  let dataset: Awaited<ReturnType<typeof loadDataset>> | undefined
  if (target.datasetId) {
    dataset = await loadDataset(target.datasetId)
    if (observationId && dataset.parent_id !== observationId) return invalid()
    observationId = dataset.parent_id || ''
  }
  if (observationId) {
    const observation = store.observations.find((item) => item.id === observationId)
    if (!observation || (experimentId && observation.parent_id !== experimentId)) return invalid()
    experimentId = observation.parent_id || ''
  }
  if (experimentId && !store.experiments.some((item) => item.id === experimentId)) return invalid()
  if (['map', 'attributes', 'table'].includes(target.page) && !observationId) return invalid()
  if (target.page === 'table' && dataset?.data.kind !== 'table') return invalid()
  if (store.workspace !== workspace) return invalid()
  if (observationId) {
    if (!(await store.switchObservation(observationId))) return false
  } else if (experimentId && !(await store.selectExperiment(experimentId))) return false
  if (dataset) store.datasetId = dataset.id
  useWorkbenchMode().change('classic')
  await nextTick()
  store.openDocument(target.page as DocumentType)
  return true
}

async function loadDataset(id: string) {
  const { api, unwrap } = await import('../api/client')
  const dataset = unwrap(await api().GET('/api/v1/datasets')).find((item) => item.id === id)
  if (!dataset) throw new Error(t('classicTargetUnavailable'))
  return dataset
}
