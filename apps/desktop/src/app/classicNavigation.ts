import { nextTick } from 'vue'
import { useWorkbench, type DocumentType } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t } from './i18n'
import { api, unwrap } from '../api/client'
import type { paths } from '../api/schema'
import { usePhenotypeView } from '../phenotyping/state'

type EntityKind =
  paths['/api/v1/navigation/{kind}/{identifier}']['get']['parameters']['path']['kind']
const entityKinds = new Set<string>([
  'experiment',
  'observation',
  'dataset',
  'plot',
  'field',
  'job',
  'measurement',
  'measurement_job',
  'analysis',
  'report',
  'recipe',
  'pointcloud_result',
  'raster_regression',
  'selection_set',
  'plot_comparison',
  'measurement_batch',
  'phenotype_result_set',
  'trial_plot',
  'material',
] satisfies EntityKind[])
let navigation = 0

export async function openEntityPage(
  type: string,
  id: string,
  show: (page: DocumentType, current: () => boolean) => void | Promise<void>,
  workspaceId?: string,
): Promise<boolean> {
  if (!entityKinds.has(type)) throw new Error(t('classicTargetUnavailable'))
  const store = useWorkbench()
  const project = store.workspace
  const request = ++navigation
  const current = () => request === navigation && store.workspace === project
  const target = unwrap(
    await api().GET('/api/v1/navigation/{kind}/{identifier}', {
      params: {
        path: { kind: type as EntityKind, identifier: id },
        query: { workspace_id: workspaceId || project.project?.id, experiment_id: store.experimentId || undefined },
      },
    }),
  )
  if (!current()) return false
  if (target.observation_id || target.experiment_id) {
    await store.refreshHierarchy()
    if (!current()) return false
    const allowed = target.observation_id
      ? await store.switchObservation(target.observation_id, current)
      : await store.selectExperiment(target.experiment_id!, current, false)
    if (!allowed || !current()) return false
  }
  if (target.dataset_id) {
    store.datasetId = target.dataset_id
    store.inspectorFocus = 'layer'
  }
  if (target.plot_id) store.selectedIds = [target.plot_id]
  if (target.field_id) store.fieldId = target.field_id
  if (target.job_id) store.focusedJobId = target.job_id
  if (target.phenotype_tab) {
    const view = usePhenotypeView()
    view.show(target.phenotype_tab, target.result_id || '')
    view.referenceType = type
    view.reportId = target.report_id || ''
    if (target.phenotype_tab === 'results')
      view.evidence = {
        rows: target.measurements || [],
        jobId: target.result_id || '',
        files: target.files || [],
        sourceUnavailable: target.source_unavailable || false,
        plotSnapshot: target.plot_snapshot || null,
      }
  }
  await show(target.page, current)
  if (!current()) return false
  if (target.dataset_id || target.plot_id) {
    await nextTick()
    requestAnimationFrame(() => {
      if (!current() || store.observationId !== target.observation_id) return
      if (target.plot_id) store.mapAction('fitPlots', 'selection')
      else if (target.page === 'map') store.mapAction('extent')
    })
  }
  return true
}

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

export interface ClassicEntityTarget {
  entityType: string
  entityId: string
  workspaceId?: string
}

export function openClassicEntity(target: ClassicEntityTarget): Promise<boolean> {
  const store = useWorkbench()
  return openEntityPage(target.entityType, target.entityId, async (page, current) => {
    useWorkbenchMode().change('classic')
    await nextTick()
    if (current()) store.openDocument(page)
  }, target.workspaceId)
}

/** Navigation is user initiated; all targets are resolved against fresh shared domain records. */
export async function openClassicPage(target: ClassicTarget): Promise<boolean> {
  const store = useWorkbench()
  const workspace = store.workspace
  const request = ++navigation
  const current = () => store.workspace === workspace && request === navigation
  const invalid = () => {
    throw new Error(t('classicTargetUnavailable'))
  }
  if (!workspace.path || !pages.has(target.page as DocumentType)) return invalid()
  if (target.workspaceId && target.workspaceId !== workspace.project?.id) return invalid()
  await store.refreshHierarchy()
  if (!current()) return false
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
  if (!current()) return false
  if (observationId) {
    if (!(await store.switchObservation(observationId, current))) return false
  } else if (experimentId && !(await store.selectExperiment(experimentId, current, false)))
    return false
  if (!current()) return false
  if (dataset) store.datasetId = dataset.id
  useWorkbenchMode().change('classic')
  await nextTick()
  if (!current()) return false
  store.openDocument(target.page as DocumentType)
  return true
}

async function loadDataset(id: string) {
  const dataset = unwrap(await api().GET('/api/v1/datasets')).find((item) => item.id === id)
  if (!dataset) throw new Error(t('classicTargetUnavailable'))
  return dataset
}
