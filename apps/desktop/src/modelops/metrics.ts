export type MetricValues = Record<string, number | null | undefined>

/** The figure candidates of one task are compared by: mAP50, mIoU or Top-1. */
export function headlineMetric(values: MetricValues | undefined) {
  return values?.map50 ?? values?.miou ?? values?.top1 ?? undefined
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
