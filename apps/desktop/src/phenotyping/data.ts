import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { useWorkbench, type RecordView } from '../stores/workbench'

export type Algorithm = components['schemas']['AlgorithmView']
export type Measurement = components['schemas']['MeasurementView']
export type Recipe = components['schemas']['RecipeView']
export type MeasurementRequest = components['schemas']['MeasurementRequest']
export type AnalysisRequest = components['schemas']['AnalysisRequest']
export type Analysis = components['schemas']['AnalysisView']
export type Report = components['schemas']['ReportView']
export const traitKey = (item: Measurement) => item.analysis_key || item.trait

export function traitChoices(rows: Measurement[]) {
  const methods = new Map<string, Measurement>()
  for (const row of rows) methods.set(traitKey(row), row)
  const labelCounts = new Map<string, number>()
  for (const row of methods.values())
    labelCounts.set(row.trait_label, (labelCounts.get(row.trait_label) || 0) + 1)
  return Array.from(methods, ([value, row]) => {
    const sameLabel = (labelCounts.get(row.trait_label) || 0) > 1
    const expression = row.trait === 'band_math' ? String(row.params.expression || '') : ''
    const detail = sameLabel ? [expression, row.method_signature?.slice(0, 8)].filter(Boolean) : []
    return { value, unit: row.unit, label: [row.trait_label, ...detail].join(' · ') }
  })
}

export const usePhenotyping = defineStore('phenotyping-data', () => {
  const workbench = useWorkbench()
  const algorithms = ref<Algorithm[]>([])
  const measurements = ref<Measurement[]>([])
  const recipes = ref<Recipe[]>([])
  const analyses = ref<Analysis[]>([])
  const reports = ref<Report[]>([])
  const datasets = ref<Record<string, RecordView[]>>({})
  const loading = ref(false)
  const revision = ref(0)
  const pending = new Map<string, string>()
  let generation = 0
  let datasetGeneration = 0
  const context = computed(() => `${workbench.workspace.path || ''}:${workbench.experimentId}`)
  const observations = computed(() =>
    workbench.experimentId ? workbench.experimentObservations : workbench.observations,
  )
  const allTraitOptions = computed(() => traitChoices(measurements.value))
  const traitOptions = computed(() => {
    const numeric = new Set(
      measurements.value
        .filter((row) => row.value !== null && Number.isFinite(row.value))
        .map(traitKey),
    )
    return allTraitOptions.value.filter((option) => numeric.has(option.value))
  })
  const labels = computed(() =>
    Object.fromEntries([
      ...measurements.value.map((item) => [item.trait, item.trait_label]),
      ...allTraitOptions.value.map((item) => [item.value, item.label]),
    ]),
  )
  const relevantAnalyses = computed(() => {
    const ids = new Set(observations.value.map((observation) => observation.id))
    return analyses.value.filter((analysis) =>
      analysis.request.observation_ids.some((id) => ids.has(id)),
    )
  })
  const relevantReports = computed(() => {
    const ids = new Set(relevantAnalyses.value.map((analysis) => analysis.id))
    return reports.value.filter((report) => report.analysis_ids.some((id) => ids.has(id)))
  })
  async function refresh() {
    const workspace = workbench.workspace
    const scope = context.value
    if (!workspace.path) return
    const current = ++generation
    loading.value = true
    try {
      const [catalog, rows, methods, analysisResults, generatedReports] = await Promise.all([
        api().GET('/api/v1/phenotyping/algorithms').then(unwrap),
        api()
          .GET('/api/v1/phenotyping/measurements', {
            params: { query: { experiment_id: workbench.experimentId || undefined, latest: true } },
          })
          .then(unwrap),
        api().GET('/api/v1/phenotyping/recipes').then(unwrap),
        api().GET('/api/v1/analysis').then(unwrap),
        api().GET('/api/v1/reports').then(unwrap),
      ])
      if (current !== generation || workspace !== workbench.workspace || scope !== context.value) return
      algorithms.value = catalog
      measurements.value = rows
      recipes.value = methods
      analyses.value = analysisResults
      reports.value = generatedReports
      revision.value++
    } finally {
      if (current === generation) loading.value = false
    }
  }
  async function loadDatasets() {
    const current = ++datasetGeneration
    const boundContext = context.value
    const workspace = workbench.workspace
    const entries = await Promise.all(
      observations.value.map(async (observation) => {
        const records = unwrap(
          await api().GET('/api/v1/datasets', {
            params: { query: { observation_id: observation.id } },
          }),
        )
        return [observation.id, records.filter((item) => item.data.kind === 'raster')] as const
      }),
    )
    if (current === datasetGeneration && context.value === boundContext && workbench.workspace === workspace)
      datasets.value = Object.fromEntries(entries)
  }
  function operationKey(body: unknown): string {
    const signature = JSON.stringify({ context: context.value, body })
    if (!pending.has(signature)) pending.set(signature, crypto.randomUUID())
    return pending.get(signature)!
  }
  function acknowledge(body: unknown) {
    pending.delete(JSON.stringify({ context: context.value, body }))
  }
  function rememberJob(job: components['schemas']['JobView']) {
    if (!workbench.jobs.some((item) => item.id === job.id)) workbench.jobs.push(job)
  }
  async function measure(body: MeasurementRequest) {
    const job = unwrap(
      await api().POST('/api/v1/phenotyping/measurements', {
        body,
        headers: { 'Idempotency-Key': operationKey(body) },
      }),
    )
    acknowledge(body)
    rememberJob(job)
    return job
  }
  async function analyze(body: AnalysisRequest) {
    const job = unwrap(
      await api().POST('/api/v1/analysis', {
        body,
        headers: { 'Idempotency-Key': operationKey(body) },
      }),
    )
    acknowledge(body)
    rememberJob(job)
    return job
  }
  async function report(analysisIds: string[], title: string) {
    const body = { analysis_ids: analysisIds, title }
    const job = unwrap(
      await api().POST('/api/v1/reports', {
        body,
        headers: { 'Idempotency-Key': operationKey(body) },
      }),
    )
    acknowledge(body)
    rememberJob(job)
    return job
  }
  async function saveRecipe(jobId: string, name: string) {
    const saved = unwrap(
      await api().POST('/api/v1/phenotyping/recipes', {
        body: { job_id: jobId, name },
      }),
    )
    recipes.value = [...recipes.value.filter((recipe) => recipe.id !== saved.id), saved]
    return saved
  }
  async function replay(recipeId: string, body: components['schemas']['RecipeReplayRequest']) {
    const request = { recipe_id: recipeId, ...body }
    const job = unwrap(
      await api().POST('/api/v1/phenotyping/recipes/{recipe_id}:run', {
        params: { path: { recipe_id: recipeId } },
        body,
        headers: { 'Idempotency-Key': operationKey(request) },
      }),
    )
    acknowledge(request)
    rememberJob(job)
    return job
  }
  watch(
    [() => workbench.workspace, () => workbench.experimentId],
    () => {
      generation++
      measurements.value = []
      recipes.value = []
      analyses.value = []
      reports.value = []
      datasets.value = {}
      pending.clear()
      if (workbench.workspace.path)
        void workbench.perform(async () => {
          await Promise.all([refresh(), loadDatasets()])
        })
    },
    { immediate: true },
  )
  watch(
    () => observations.value.map((item) => item.id).join(','),
    () => {
      if (workbench.workspace.path) void workbench.perform(loadDatasets)
    },
  )
  watch(
    () => workbench.jobs.filter(job => job.type === 'import' && job.state === 'succeeded').map(job => job.id).join('|'),
    () => { if (workbench.workspace.path) void workbench.perform(loadDatasets) },
  )
  watch(
    () => workbench.jobs.map((job) => `${job.id}:${job.state}`).join('|'),
    (value, previous) => {
      if (value !== previous && workbench.workspace.path) void workbench.perform(refresh)
    },
  )
  return {
    algorithms,
    measurements,
    recipes,
    analyses,
    reports,
    datasets,
    loading,
    revision,
    observations,
    traitOptions,
    allTraitOptions,
    labels,
    relevantAnalyses,
    relevantReports,
    refresh,
    loadDatasets,
    measure,
    analyze,
    report,
    saveRecipe,
    replay,
  }
})
