import type { CvTask } from '../stores/modelops'
import type { ModelopsKey } from './zh-CN'

export type MetricValues = Record<string, number | null | undefined>

/** The figure candidates of one task are compared by: mAP50, mIoU or Top-1. */
export function headlineMetric(values: MetricValues | undefined) {
  return values?.map50 ?? values?.miou ?? values?.top1 ?? undefined
}

/** Localized label key for the primary metric of a task type. */
export function headlineMetricKey(taskType: string | undefined): ModelopsKey {
  if (taskType === 'semantic_segmentation') return 'miou'
  if (taskType === 'image_classification') return 'top1'
  if (taskType === 'instance_segmentation') return 'maskMap50'
  return 'map50'
}

/** The same figure as reported per epoch by the training runtimes. */
export function headlineTrainingMetric(values: MetricValues | undefined) {
  return (
    values?.['metrics/mAP50(B)'] ??
    values?.['metrics/mAP50(M)'] ??
    values?.['metrics/mIoU'] ??
    values?.['metrics/accuracy_top1'] ??
    undefined
  )
}

export interface TaskStatusBadge {
  label: ModelopsKey
  tone: 'muted' | 'info' | 'accent' | 'warning'
  spinning?: boolean
}

/** Concise status badge replacing the misleading 8-stage denominator. */
export function taskStatusBadge(task: CvTask): TaskStatusBadge {
  const stage = (name: string) => task.stages.find((item) => item.stage === name)?.state
  if (stage('training') === 'active') return { label: 'statusTraining', tone: 'info', spinning: true }
  if (stage('registration') === 'done') return { label: 'registered', tone: 'accent' }
  if (stage('evaluation') === 'done') return { label: 'statusReadyRegister', tone: 'accent' }
  if (stage('training') === 'done') return { label: 'statusReadyEval', tone: 'info' }
  if (stage('training') === 'attention' || stage('annotation') === 'attention')
    return { label: 'attention', tone: 'warning' }
  if ((task.counts.cv_dataset ?? 0) > 0) return { label: 'statusPreparing', tone: 'muted' }
  return { label: 'statusNeedData', tone: 'muted' }
}
