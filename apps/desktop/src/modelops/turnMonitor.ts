import type { Block } from '../agentic/agui'
import type { AgentRun } from '../stores/agent'
import type { CvJob, CvRecord, TrainingMetric } from '../stores/modelops'
import { headlineMetric, headlineMetricKey, headlineTrainingMetric } from './metrics'
import { formatNumber, mt } from './zh-CN'

const JOB_SUBMIT_TOOLS = new Set([
  'submit_cv_training',
  'resume_cv_training',
  'evaluate_cv_candidate',
  'import_cv_dataset',
  'check_cv_applicability',
  'extract_cv_features',
  'run_cv_annotation_checks',
  'run_sam3_annotation',
  'install_cv_runtime',
  'install_workshop_example',
  'extract_image_series',
  'analyze_image_series',
  'reproduce_image_series',
  'extract_leaf_images',
  'run_image_research_script',
])

/** A finished computation is a deliverable only after its study is published. */
export function completedImageStudyIds(jobs: CvJob[]): string[] {
  return [...new Set(jobs.flatMap((job) => {
    if (job.state !== 'succeeded' || job.publication_state !== 'published') return []
    const result = job.result as { op?: string; study?: { id?: unknown } } | null
    return result?.op === 'image_study' && typeof result.study?.id === 'string'
      ? [result.study.id] : []
  }))]
}

export interface KpiCardItem {
  key: string
  label: string
  value: string
  sub?: string
  delta?: string
  deltaPositive?: boolean
  primary?: boolean
}

export interface MetricChartSeries {
  key: string
  label: string
  points: { x: number; y: number }[]
}

export interface TrainingEffectSummary {
  currentEpoch: number | null
  totalEpochs: number | null
  elapsedSeconds: number | null
  etaSeconds: number | null
  bestEpoch: number | null
  kpis: KpiCardItem[]
  series: MetricChartSeries[]
}

export interface EvaluationEffectSummary {
  testImages: number
  testGroups: number | null
  parityPassed: boolean | null
  kpis: KpiCardItem[]
}

/** Resolves the active crosshair point from direct hover or linked epoch synchronization. */
export function resolveLinkedChartPoint(
  points: { x: number; y: number }[],
  localIndex: number | null,
  linked?: boolean,
  hoverX?: number | null,
): { x: number; y: number } | null {
  if (!points.length) return null
  if (localIndex !== null && localIndex >= 0 && localIndex < points.length) {
    return points[localIndex]
  }
  if (linked && hoverX !== null && hoverX !== undefined) {
    let best = 0
    for (let index = 1; index < points.length; index++) {
      if (Math.abs(points[index].x - hoverX) < Math.abs(points[best].x - hoverX)) best = index
    }
    return points[best]
  }
  return null
}

/** True when a spine step group contains only non-failed `await_jobs` calls. */
export function isSoloAwaitJobsSegment(blocks: Block[]): boolean {
  return (
    blocks.length > 0 &&
    blocks.every(
      (block) => block.kind === 'tool' && block.name === 'await_jobs' && block.status !== 'error',
    )
  )
}

/** Collects workshop Job IDs created or watched by one conversation turn, preserving order. */
export function extractTurnJobIds(run: AgentRun, blocks: Block[], jobs: CvJob[]): string[] {
  const ordered: string[] = []
  const add = (id: unknown) => {
    if (typeof id === 'string' && id && !ordered.includes(id)) ordered.push(id)
  }
  for (const block of blocks) {
    if (block.kind !== 'tool') continue
    if (JOB_SUBMIT_TOOLS.has(block.name) && block.result) {
      try {
        const parsed = JSON.parse(block.result) as { id?: unknown; job_id?: unknown }
        add(parsed.id ?? parsed.job_id)
      } catch {
        // Ignore non-JSON error payloads.
      }
    } else if (block.name === 'await_jobs' && block.args) {
      try {
        const parsed = JSON.parse(block.args) as { job_ids?: unknown[] }
        if (Array.isArray(parsed.job_ids)) for (const id of parsed.job_ids) add(id)
      } catch {
        // Streaming args may still be partial.
      }
    }
  }
  for (const job of jobs) {
    if (job.owner_run_id === run.id) add(job.id)
  }
  for (const watched of run.watched_jobs ?? []) add(watched.id)
  return ordered
}

export function formatCompactDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return ''
  const total = Math.round(seconds)
  if (total < 60) return `${total}s`
  const minutes = Math.floor(total / 60)
  const remSeconds = total % 60
  if (minutes < 60) return remSeconds ? `${minutes}m ${remSeconds}s` : `${minutes}m`
  const hours = Math.floor(minutes / 60)
  const remMinutes = minutes % 60
  return remMinutes ? `${hours}h ${remMinutes}m` : `${hours}h`
}

function metricSeriesLabel(key: string): string {
  if (key === 'val/loss') return mt('valLoss')
  if (key === 'train/loss') return mt('trainLoss')
  if (key.startsWith('train/')) return `${mt('training')} · ${key.slice(6)}`
  if (key.startsWith('val/')) return `${mt('val')} · ${key.slice(4)}`
  return key.replace(/^metrics\//, '')
}

function primaryMetricKey(values: Record<string, number>, taskType?: string): string | undefined {
  const candidates =
    taskType === 'semantic_segmentation'
      ? ['metrics/mIoU', 'miou']
      : taskType === 'instance_segmentation'
        ? ['metrics/mAP50(M)', 'metrics/mAP50(B)', 'mask_map50', 'map50']
        : taskType === 'image_classification'
          ? ['metrics/accuracy_top1', 'top1']
          : ['metrics/mAP50(B)', 'metrics/mAP50(M)', 'map50', 'metrics/mIoU', 'metrics/accuracy_top1']
  return candidates.find((key) => typeof values[key] === 'number')
}

function sumLosses(values: Record<string, number>, prefix: 'train/' | 'val/'): number | undefined {
  if (typeof values[`${prefix}loss`] === 'number') return values[`${prefix}loss`]
  const keys = Object.keys(values).filter((key) => key.startsWith(prefix) && key.endsWith('loss'))
  if (!keys.length) return undefined
  return keys.reduce((acc, key) => acc + values[key], 0)
}

/** Derives real-time validation KPIs, best-epoch gain, ETA and ordered metric curves. */
export function summarizeTrainingEffect(
  rows: TrainingMetric[],
  taskType?: string,
  fallbackMetrics?: Record<string, number>,
): TrainingEffectSummary {
  const epochRows = rows.filter((row) => !row.final && row.metrics && Object.keys(row.metrics).length > 0)
  const finalRow = [...rows].reverse().find((row) => row.final && row.metrics)
  const latestRow = epochRows.at(-1) ?? finalRow
  const latestValues: Record<string, number> = {
    ...(fallbackMetrics ?? {}),
    ...(latestRow?.metrics ?? {}),
  }
  const currentEpoch = latestRow?.epoch ?? null
  const totalEpochs = latestRow?.epochs ?? null
  const elapsedSeconds = latestRow?.elapsed_seconds ?? null
  const etaSeconds =
    currentEpoch && totalEpochs && currentEpoch < totalEpochs && elapsedSeconds && elapsedSeconds > 0
      ? Math.round((elapsedSeconds / currentEpoch) * (totalEpochs - currentEpoch))
      : null

  const primaryKey = primaryMetricKey(latestValues, taskType)
  let bestValue: number | undefined
  let bestEpoch: number | null = null
  for (const row of epochRows) {
    const val = primaryKey ? row.metrics?.[primaryKey] : headlineTrainingMetric(row.metrics)
    if (typeof val === 'number' && (bestValue === undefined || val > bestValue)) {
      bestValue = val
      bestEpoch = row.epoch ?? null
    }
  }
  if (finalRow && primaryKey && typeof finalRow.metrics?.[primaryKey] === 'number') {
    const finalVal = finalRow.metrics[primaryKey]
    if (bestValue === undefined || finalVal >= bestValue) bestValue = finalVal
  }

  const kpis: KpiCardItem[] = []
  const headlineVal =
    (primaryKey ? latestValues[primaryKey] : undefined) ?? headlineTrainingMetric(latestValues)
  if (typeof headlineVal === 'number') {
    const firstVal =
      epochRows.length >= 2
        ? primaryKey
          ? epochRows[0].metrics?.[primaryKey]
          : headlineTrainingMetric(epochRows[0].metrics)
        : undefined
    const diff = typeof firstVal === 'number' ? headlineVal - firstVal : undefined
    const delta =
      diff !== undefined && Math.abs(diff) >= 0.0005
        ? `${diff >= 0 ? '+' : ''}${formatNumber(diff, 3)}`
        : undefined
    const bestSub =
      bestValue !== undefined
        ? bestEpoch
          ? `${mt('bestAtEpoch')} ${formatNumber(bestValue, 3)} · ${bestEpoch} ${mt('epoch')}`
          : `${mt('bestAtEpoch')} ${formatNumber(bestValue, 3)}`
        : undefined
    kpis.push({
      key: 'headline',
      label: `${mt('val')} ${mt(headlineMetricKey(taskType))}`,
      value: formatNumber(headlineVal, 3),
      sub: bestSub,
      delta,
      deltaPositive: diff === undefined ? undefined : diff >= 0,
      primary: true,
    })
  }

  if (typeof latestValues['metrics/dice'] === 'number') {
    const pxAcc = latestValues['metrics/pixel_accuracy']
    kpis.push({
      key: 'dice',
      label: mt('dice'),
      value: formatNumber(latestValues['metrics/dice'], 3),
      sub: typeof pxAcc === 'number' ? `${mt('pixelAccuracy')} ${formatNumber(pxAcc, 3)}` : undefined,
    })
  }

  const classIouKeys = Object.keys(latestValues).filter(
    (key) => key.startsWith('metrics/IoU(') && key !== 'metrics/IoU(FG)',
  )
  if (classIouKeys.length === 1) {
    const className = classIouKeys[0].slice(12, -1)
    kpis.push({
      key: 'class_iou',
      label: `${className} IoU`,
      value: formatNumber(latestValues[classIouKeys[0]], 3),
    })
  } else if (typeof latestValues['metrics/IoU(FG)'] === 'number') {
    kpis.push({
      key: 'fg_iou',
      label: mt('foregroundIou'),
      value: formatNumber(latestValues['metrics/IoU(FG)'], 3),
    })
  }

  const map95 = latestValues['metrics/mAP50-95(M)'] ?? latestValues['metrics/mAP50-95(B)']
  if (typeof map95 === 'number') {
    kpis.push({
      key: 'map50_95',
      label: mt('map50_95'),
      value: formatNumber(map95, 3),
    })
  }

  const precision = latestValues['metrics/precision(M)'] ?? latestValues['metrics/precision(B)']
  const recall = latestValues['metrics/recall(M)'] ?? latestValues['metrics/recall(B)']
  if (typeof precision === 'number') {
    kpis.push({
      key: 'precision',
      label: mt('precision'),
      value: formatNumber(precision, 3),
      sub: typeof recall === 'number' ? `${mt('recall')} ${formatNumber(recall, 3)}` : undefined,
    })
  }

  if (typeof latestValues['metrics/accuracy_top5'] === 'number') {
    kpis.push({
      key: 'top5',
      label: mt('top5'),
      value: formatNumber(latestValues['metrics/accuracy_top5'], 3),
    })
  }

  const valLoss = sumLosses(latestValues, 'val/')
  const trainLoss = sumLosses(latestValues, 'train/')
  if (valLoss !== undefined || trainLoss !== undefined) {
    kpis.push({
      key: 'loss',
      label: valLoss !== undefined ? mt('valLoss') : mt('trainLoss'),
      value: formatNumber(valLoss ?? trainLoss, 4),
      sub:
        valLoss !== undefined && trainLoss !== undefined
          ? `${mt('trainLoss')} ${formatNumber(trainLoss, 4)}`
          : undefined,
    })
  }

  const keys = new Set<string>()
  for (const row of epochRows) for (const key of Object.keys(row.metrics ?? {})) keys.add(key)
  const rawSeries: MetricChartSeries[] = [...keys]
    .map((key) => ({
      key,
      label: metricSeriesLabel(key),
      points: epochRows
        .filter((row) => typeof row.metrics?.[key] === 'number')
        .map((row) => ({ x: row.epoch ?? 0, y: row.metrics[key] })),
    }))
    .filter((item) => item.points.length >= 2)

  // Pair the primary accuracy curve with the primary loss curve in the first two slots.
  const rank = (key: string) => {
    if (key === primaryKey) return 0
    if (/^metrics\/(mAP50\(|mIoU|accuracy_top1)/.test(key)) return 1
    if (key === 'val/loss') return 2
    if (key.startsWith('val/') && key.endsWith('loss')) return 3
    if (key === 'train/loss') return 4
    if (key.startsWith('train/') && key.endsWith('loss')) return 5
    if (/dice|mAP50-95|IoU\(/.test(key)) return 6
    return 7
  }
  rawSeries.sort((a, b) => rank(a.key) - rank(b.key) || a.key.localeCompare(b.key))
  if (rawSeries.length > 2) {
    const lossIdx = rawSeries.findIndex((item) => item.key.includes('loss'))
    if (lossIdx > 1) {
      const [lossSeries] = rawSeries.splice(lossIdx, 1)
      rawSeries.splice(1, 0, lossSeries)
    }
  }

  return {
    currentEpoch,
    totalEpochs,
    elapsedSeconds,
    etaSeconds,
    bestEpoch,
    kpis: kpis.slice(0, 4),
    series: rawSeries,
  }
}

/** Summarizes an independent locked-test `cv_evaluation` record for inline conversation display. */
export function summarizeEvaluationEffect(
  record: CvRecord | Record<string, unknown>,
  taskType?: string,
): EvaluationEffectSummary {
  const data = ('data' in record && record.data && typeof record.data === 'object'
    ? record.data
    : record) as Record<string, unknown>
  const metrics = (data.metrics ?? {}) as Record<string, number | null | undefined>
  const onnx = (data.onnx_metrics ?? {}) as Record<string, number | null | undefined>
  const parity = (data.parity ?? {}) as Record<string, unknown>
  const counts = (data.counts ?? {}) as Record<string, number | null | undefined>
  const coverage = (data.coverage ?? {}) as Record<string, number | null | undefined>

  const kpis: KpiCardItem[] = []
  const primary = headlineMetric(metrics)
  const onnxPrimary = headlineMetric(onnx)
  if (typeof primary === 'number') {
    kpis.push({
      key: 'headline',
      label: `${mt('test')} ${mt(headlineMetricKey(taskType))}`,
      value: formatNumber(primary, 3),
      sub: typeof onnxPrimary === 'number' ? `ONNX ${formatNumber(onnxPrimary, 3)}` : undefined,
      primary: true,
    })
  }
  if (typeof metrics.dice === 'number') {
    kpis.push({
      key: 'dice',
      label: mt('dice'),
      value: formatNumber(metrics.dice, 3),
      sub:
        typeof metrics.foreground_iou === 'number'
          ? `${mt('foregroundIou')} ${formatNumber(metrics.foreground_iou, 3)}`
          : undefined,
    })
  }
  if (typeof metrics.map50_95 === 'number') {
    kpis.push({
      key: 'map50_95',
      label: mt('map50_95'),
      value: formatNumber(metrics.map50_95, 3),
    })
  }
  if (typeof metrics.precision === 'number') {
    kpis.push({
      key: 'precision',
      label: mt('precision'),
      value: formatNumber(metrics.precision, 3),
      sub:
        typeof metrics.recall === 'number'
          ? `${mt('recall')} ${formatNumber(metrics.recall, 3)}`
          : undefined,
    })
  }
  if (typeof coverage.mae === 'number') {
    kpis.push({
      key: 'coverage_mae',
      label: mt('coverageMae'),
      value: `${formatNumber(coverage.mae, 2)}%`,
      sub:
        typeof coverage.r2 === 'number'
          ? `${mt('coverageR2')} ${formatNumber(coverage.r2, 3)}`
          : undefined,
    })
  }
  if (typeof counts.mae === 'number') {
    kpis.push({
      key: 'count_mae',
      label: mt('countMae'),
      value: formatNumber(counts.mae, 2),
      sub:
        typeof counts.r2 === 'number' ? `${mt('countR2')} ${formatNumber(counts.r2, 3)}` : undefined,
    })
  }
  return {
    testImages: Number(data.test_images ?? 0),
    testGroups: typeof data.test_groups === 'number' ? data.test_groups : null,
    parityPassed: typeof parity.passed === 'boolean' ? parity.passed : null,
    kpis: kpis.slice(0, 4),
  }
}
