import type { components } from '../api/schema'
import { mt, mtOr } from './zh-CN'

export type ImageStudy = components['schemas']['ImageStudyView']

export function studyKindLabel(study: ImageStudy): string {
  if (study.kind === 'leaf_extraction') return mt('studyLeafExtraction')
  if (study.kind === 'script_analysis') return mt('studyScriptAnalysis')
  return mt(study.kind === 'analysis' ? 'studyAnalysis' : 'studyExtraction')
}

export function studySampleLabel(study: ImageStudy): string {
  return study.kind === 'leaf_extraction' || study.kind === 'script_analysis'
    ? `${study.image_count} ${mt('studyImages')}`
    : `${study.subject_count} ${mt('studySubjects')} · ${study.image_count} ${mt('studyImages')}`
}

export const imageStudyTraits = [
  'leaf_count',
  'projected_leaf_area',
  'average_leaf_area',
  'diameter',
  'perimeter',
  'compactness',
  'stockiness',
] as const

export function studyImages(study: ImageStudy): string[] {
  return (study.files ?? []).filter((file) => /\.(png|jpe?g|webp)$/i.test(file))
}

export function preferredStudyImage(study: ImageStudy): string {
  const images = studyImages(study)
  const analysis = study.recipe?.analysis as { trait?: string } | undefined
  const trait = String(study.summary?.trait ?? analysis?.trait ?? '')
  return images.find((file) => file.split('/').at(-1) === `${trait}.png`) ?? images[0] ?? ''
}

export function studyFileUrl(studyId: string, file: string): string {
  return `/api/v1/cv/image-studies/${encodeURIComponent(studyId)}/file?path=${encodeURIComponent(file)}`
}

export function studyFileLabel(file: string): string {
  const name = file.split('/').at(-1) ?? file
  const labels: Record<string, string> = {
    'phenotypes.csv': mt('studyPhenotypes'),
    'growth_summary.csv': mt('studyGrowthSummary'),
    'mixed_anova.csv': mt('studyAnova'),
    'tukey_kramer.csv': mt('studyTukey'),
    'subject_means.csv': mt('studySubjectMeans'),
    'analysis_input.csv': mt('studyAnalysisInput'),
    'recipe.json': mt('studyPipeline'),
    'instance_masks.zip': mt('studyMasks'),
    'analysis.py': mt('studyScript'),
    'analysis.json': mt('studyStatistics'),
    'input.csv': mt('studyAnalysisInput'),
    'regression.csv': mt('studyRegression'),
  }
  return labels[name] ?? mtOr(name.replace(/\.png$/i, ''))
}

export function studyTimeLabel(study: ImageStudy): string {
  if (study.kind === 'leaf_extraction') return mt('studyLeafPixels')
  if (study.kind === 'script_analysis') return mt('studyScriptAnalysis')
  if (study.kind === 'analysis') {
    const analysis = study.recipe?.analysis as { time_bin?: string } | undefined
    const day = (study.summary?.time_bin ?? analysis?.time_bin) === 'day'
    const count = study.summary?.time_count
    return `${mt(day ? 'studyDay' : 'studyObservation')}${count == null ? '' : ` · ${count} ${mt(day ? 'studyDays' : 'studyTimePoints')}`}`
  }
  const request = study.recipe?.request as { time_min?: number; time_max?: number } | undefined
  return request?.time_min != null || request?.time_max != null
    ? `${request.time_min ?? '—'}–${request.time_max ?? '—'}`
    : mt('studyAllTimes')
}
