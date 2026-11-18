import type { Job } from '../stores/workbench'

export function jobOutputTarget(job: Job) {
  const result = job.result
  if (job.state !== 'succeeded' || !result) return
  if (result.analysis_id) return { type: 'analysis', id: result.analysis_id }
  if (result.report_id) return { type: 'report', id: result.report_id }
  if (result.pointcloud_result_id)
    return { type: 'pointcloud_result', id: result.pointcloud_result_id }
  if (result.regression_id) return { type: 'raster_regression', id: result.regression_id }
  if (result.measurement_ids?.length) return { type: 'measurement_job', id: job.id }
  const dataset = result.dataset_id || result.dataset_ids?.[0]
  if (dataset) return { type: 'dataset', id: dataset }
}
