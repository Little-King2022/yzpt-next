<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, authorizedFetch, unwrap } from '../api/client'
import type { components } from '../api/schema'
import type { RecordView } from '../stores/workbench'
import { usePhenotypeView } from './state'
import { usePhenotyping } from './data'
import { openWorkflowEntity, useWorkflowRecords, type WorkflowVersion } from './workflow-ui'
import { wf, workflowLabel } from './workflow-i18n'

const { workbench, experimentId, context, history, refresh } = useWorkflowRecords()
const phenotype = usePhenotyping()
const view = usePhenotypeView()
const reference = ref('')
const observations = ref<string[]>([])
const layout = ref<WorkflowVersion>()
const draft = ref<Record<string, unknown>>()
const draftSignature = ref('')
const linkOverrides = ref<Record<string, string>>({})
const mode = ref<'design' | 'field'>('design')
const tables = ref<RecordView[]>([])
const tableId = ref('')
const columns = ref<Record<string, string>>({})
const tablePreview = ref<Record<string, unknown>>()
const plotId = ref('')
const sequence = ref<number | null>(null)
const recodePlot = ref('')
const images = ref<Record<string, string>>({})
const comparison = ref<WorkflowVersion>()
const previews = ref<(string | null)[]>([])
const reviewReason = ref('')
const reviewDecision = ref<components['schemas']['ReviewRequest']['decision']>('included')
const assigned = ref<WorkflowVersion>()
const material = ref<WorkflowVersion>()
const shownRows = ref(0)
const pageSize = 25
const busy = ref(false)
const currentSource = computed(() => tables.value.find((row) => row.id === tableId.value))
const headings = computed(() => (currentSource.value?.data.meta?.columns || []) as string[])
const fields = computed(() =>
  mode.value === 'design'
    ? [
        'plot_code',
        'material_id',
        'material_name',
        'field_code',
        'replicate',
        'block',
        'treatment',
        'entry_role',
        'row',
        'col',
      ]
    : [
        'plot_code',
        'material_id',
        'observed_at',
        'variable_id',
        'value',
        'unit',
        'sample_level',
        'sample_id',
        'method',
      ],
)
const versions = computed(
  () =>
    (draft.value || layout.value?.data)?.counts as
      { trial_plots: number; observation_plots: number; unresolved: number } | undefined,
)
type LayoutPlot = { uid: string; code: string; field_code: string }
type Link = {
  plot_id: string
  observation_id: string
  code: string
  state: string
  reason?: string
}
type ComparisonEntry = {
  name: string
  date: string
  dataset_name: string
  plot_id: string
  measurements: { id: string; trait_label: string; value: number | null; unit: string }[]
}
const plots = computed(() => ((draft.value || layout.value?.data)?.plots || []) as LayoutPlot[])
const unresolved = computed(() =>
  (((draft.value || layout.value?.data)?.links || []) as Link[]).filter(
    (row) => row.state !== 'matched',
  ),
)
const inputs = computed(() => (comparison.value?.data.inputs || []) as ComparisonEntry[])
const tableRecords = computed(
  () =>
    (tablePreview.value?.records || []) as {
      row: number
      issues: string[]
      raw: Record<string, string>
    }[],
)
const tableBody = (): components['schemas']['TableMapping'] => ({
  experiment_id: experimentId.value,
  dataset_id: tableId.value,
  columns: Object.fromEntries(Object.entries(columns.value).filter(([, value]) => value)),
  encoding: currentSource.value?.data.meta?.encoding === 'gb18030' ? 'gb18030' : 'utf-8-sig',
})
let imageGeneration = 0
function clearImages() {
  imageGeneration++
  for (const url of previews.value) if (url) URL.revokeObjectURL(url)
  previews.value = []
}
async function loadComparison(identifier: string) {
  clearImages()
  const generation = imageGeneration
  const item = unwrap(
    await api().GET('/api/v1/workflow/comparison/{identifier}', {
      params: { path: { identifier } },
    }),
  )
  if (generation !== imageGeneration) return
  comparison.value = item
  const entries = item.data.inputs as ComparisonEntry[]
  previews.value = entries.map(() => null)
  await Promise.all(
    entries.map(async (_, index) => {
      try {
        const response = await authorizedFetch(
          `/api/v1/workflow/comparison/${identifier}/image/${index}`,
        )
        if (!response.ok) return
        const blob = await response.blob()
        if (generation === imageGeneration) previews.value[index] = URL.createObjectURL(blob)
      } catch {
        // Frozen metadata and measurement links remain available independently of image files.
      }
    }),
  )
}
watch(
  context,
  (_, _old, cleanup) => {
    clearImages()
    let active = true
    cleanup(() => {
      active = false
      clearImages()
    })
    reference.value = workbench.observationId
    observations.value = workbench.experimentObservations.map((row) => row.id)
    layout.value = draft.value = undefined
    comparison.value = assigned.value = material.value = undefined
    tables.value = []
    tableId.value = plotId.value = ''
    recodePlot.value = ''
    sequence.value = null
    linkOverrides.value = images.value = {}
    if (!experimentId.value) return
    void workbench.perform(async () => {
      const datasets = unwrap(await api().GET('/api/v1/datasets'))
      if (active)
        tables.value = datasets.filter(
          (row) => row.data.kind === 'table' && observations.value.includes(row.parent_id || ''),
        )
    })
  },
  { immediate: true },
)
watch(
  () => history.value.trial_layout?.[0]?.id,
  (identifier, _, cleanup) => {
    if (!identifier) return
    let active = true
    cleanup(() => {
      active = false
    })
    void workbench.perform(async () => {
      const saved = unwrap(
        await api().GET('/api/v1/workflow/layout/{identifier}', {
          params: { path: { identifier } },
        }),
      )
      if (active) layout.value = saved
    })
  },
)
watch(
  () => [view.tab, view.analysisId, view.referenceType, context.value] as const,
  (_, _old, cleanup) => {
    material.value = undefined
    if (view.tab !== 'trialDesign' || !view.analysisId) return
    if (view.referenceType === 'trial_plot') {
      plotId.value = view.analysisId
      return
    }
    if (view.referenceType === 'material') {
      let active = true
      cleanup(() => {
        active = false
      })
      void workbench.perform(async () => {
        const data = unwrap(
          await api().GET('/api/v1/workflow/design/material/{identifier}', {
            params: {
              path: { identifier: view.analysisId },
              query: { experiment_id: experimentId.value },
            },
          }),
        )
        if (active) material.value = data
      })
    } else {
      void workbench.perform(() => loadComparison(view.analysisId))
    }
  },
  { immediate: true },
)
const layoutSignature = computed(() => JSON.stringify(layoutBody()))
watch([mode, tableId], () => {
  columns.value = {}
  assigned.value = undefined
})
watch(
  columns,
  () => {
    tablePreview.value = undefined
    shownRows.value = 0
  },
  { deep: true },
)
const observationName = (id: string) =>
  workbench.experimentObservations.find((row) => row.id === id)?.name || id
const layoutBody = (): components['schemas']['LayoutRequest'] => ({
  experiment_id: experimentId.value,
  reference_id: reference.value,
  observation_ids: observations.value,
  links: Object.fromEntries(Object.entries(linkOverrides.value).filter(([, uid]) => uid)),
})

function run(action: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true
  return workbench.perform(action).finally(() => {
    busy.value = false
  })
}
function previewLayout() {
  const scope = context.value
  return run(async () => {
    const result = unwrap(
      await api().POST('/api/v1/workflow/layout/preview', { body: layoutBody() }),
    )
    if (context.value === scope) {
      draft.value = result
      draftSignature.value = layoutSignature.value
    }
  })
}
function saveLayout() {
  const scope = context.value
  return run(async () => {
    const saved = unwrap(
      await api().POST('/api/v1/workflow/layout', {
        body: { ...layoutBody(), token: String(draft.value?.token || '') },
      }),
    )
    if (scope !== context.value) return
    layout.value = saved
    draft.value = undefined
    await refresh()
  })
}
function previewTable() {
  const scope = context.value
  return run(async () => {
    const body = tableBody()
    const result = unwrap(
      mode.value === 'design'
        ? await api().POST('/api/v1/workflow/design/preview', { body })
        : await api().POST('/api/v1/workflow/field-book/preview', { body }),
    )
    if (scope === context.value) tablePreview.value = result
  })
}
function saveTable() {
  const scope = context.value
  return run(async () => {
    const body = { ...tableBody(), token: String(tablePreview.value?.token || '') }
    const result = unwrap(
      mode.value === 'design'
        ? await api().POST('/api/v1/workflow/design', { body })
        : await api().POST('/api/v1/workflow/field-book', { body }),
    )
    if (scope !== context.value) return
    assigned.value = result
    await refresh()
  })
}
function compare() {
  if (!layout.value) return
  const scope = context.value
  return run(async () => {
    const saved = unwrap(
      await api().POST('/api/v1/workflow/comparison', {
        body: {
          layout_id: layout.value!.id,
          trial_plot_uid: plotId.value,
          inputs: Object.entries(images.value)
            .filter(([, id]) => id)
            .map(([observation_id, dataset_id]) => ({ observation_id, dataset_id })),
        },
      }),
    )
    if (scope !== context.value) return
    await loadComparison(saved.id)
    await refresh()
  })
}
function saveReview() {
  if (!comparison.value || !reviewReason.value.trim()) return
  const bound = comparison.value.id
  return run(async () => {
    unwrap(
      await api().POST('/api/v1/workflow/comparison/{identifier}/review', {
        params: { path: { identifier: bound } },
        body: {
          decision: reviewDecision.value,
          reason: reviewReason.value,
          purpose: 'analysis',
        },
      }),
    )
    if (bound === comparison.value?.id) reviewReason.value = ''
    await refresh()
  })
}
function recode() {
  if (!recodePlot.value || !sequence.value || workbench.dirty) return
  const target = recodePlot.value
  const next = sequence.value
  return run(async () => {
    await workbench.savePlots(false, { [target]: next })
    draft.value = undefined
    sequence.value = null
  })
}
</script>

<template>
  <div class="wf-grid" :aria-busy="busy">
    <section v-if="material" class="ph-card wf-wide">
      <header>
        <h2>{{ material.data.name }}</h2>
      </header>
      <div class="ph-card-content wf-scroll">
        <table class="wf-table">
          <thead>
            <tr>
              <th>{{ wf.plot_code }}</th>
              <th>{{ wf.replicate }}</th>
              <th>{{ wf.block }}</th>
              <th>{{ wf.treatment }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in material.data.records as {
                trial_plot_uid: string
                raw: Record<string, string>
              }[]"
              :key="row.trial_plot_uid"
            >
              <td>
                <button
                  class="button small"
                  @click="openWorkflowEntity('trial_plot', row.trial_plot_uid)"
                >
                  {{ row.raw.plot_code }}
                </button>
              </td>
              <td>{{ row.raw.replicate || '—' }}</td>
              <td>{{ row.raw.block || '—' }}</td>
              <td>{{ row.raw.treatment || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <section class="ph-card">
      <header>
        <h2>{{ wf.layout }}</h2>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy || !experimentId">
        <label class="ph-field"
          ><span>{{ wf.reference }}</span>
          <select v-model="reference">
            <option value="">—</option>
            <option v-for="row in workbench.experimentObservations" :key="row.id" :value="row.id">
              {{ row.name }}
            </option>
          </select>
        </label>
        <span>{{ wf.observations }}</span>
        <label v-for="row in workbench.experimentObservations" :key="row.id" class="ph-check">
          <input v-model="observations" type="checkbox" :value="row.id" />{{ row.name }}
        </label>
        <div class="wf-actions">
          <button
            class="button"
            :disabled="!reference || !observations.length"
            @click="previewLayout"
          >
            {{ wf.preview }}
          </button>
          <button
            class="button primary"
            :disabled="!draft || draftSignature !== layoutSignature"
            @click="saveLayout"
          >
            {{ wf.save }}
          </button>
        </div>
        <div v-if="versions" class="wf-metrics">
          <span
            >{{ wf.comparePlot }} <strong>{{ versions.trial_plots }}</strong></span
          >
          <span
            >{{ wf.observations }} <strong>{{ versions.observation_plots }}</strong></span
          >
          <span
            >{{ wf.conflicts }} <strong>{{ versions.unresolved }}</strong></span
          >
        </div>
        <details v-if="unresolved.length">
          <summary>{{ wf.mappings }}</summary>
          <label v-for="link in unresolved" :key="link.plot_id" class="ph-field">
            <span
              >{{ observationName(link.observation_id) }} · {{ link.code }}
              <small v-if="link.reason">{{ workflowLabel(link.reason) }}</small></span
            >
            <select v-model="linkOverrides[link.plot_id]">
              <option value="">—</option>
              <option value="new">{{ wf.newPlot }}</option>
              <option v-for="plot in plots" :key="plot.uid" :value="plot.uid">
                {{ plot.code }}
              </option>
            </select>
          </label>
        </details>
        <details v-if="workbench.collection.features.length">
          <summary>{{ wf.recode }}</summary>
          <div class="wf-actions">
            <select v-model="recodePlot" :aria-label="wf.plot_code">
              <option value="">—</option>
              <option
                v-for="row in workbench.collection.features"
                :key="String(row.id)"
                :value="String(row.id)"
              >
                {{ row.properties?.plot_code }}
              </option>
            </select>
            <input
              v-model.number="sequence"
              type="number"
              min="1"
              max="999"
              :aria-label="wf.sequence"
            />
            <button
              class="button small"
              :disabled="
                !recodePlot || !sequence || workbench.dirty || sequence < 1 || sequence > 999
              "
              @click="recode"
            >
              {{ wf.recode }}
            </button>
          </div>
        </details>
      </fieldset>
    </section>
    <section class="ph-card">
      <header>
        <h2>{{ mode === 'design' ? wf.designTable : wf.fieldBook }}</h2>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy || !experimentId">
        <select v-model="mode" :aria-label="wf.table">
          <option value="design">{{ wf.designTable }}</option>
          <option value="field">{{ wf.fieldBook }}</option>
        </select>
        <label class="ph-field"
          ><span>{{ wf.table }}</span>
          <select v-model="tableId">
            <option value="">—</option>
            <option v-for="row in tables" :key="row.id" :value="row.id">{{ row.name }}</option>
          </select>
        </label>
        <div v-if="tableId" class="wf-fields">
          <label v-for="field in fields" :key="field" class="ph-field"
            ><span>{{ workflowLabel(field) }}</span>
            <select v-model="columns[field]">
              <option value="">—</option>
              <option v-for="column in headings" :key="column" :value="column">{{ column }}</option>
            </select>
          </label>
        </div>
        <div class="wf-actions">
          <button class="button" :disabled="!tableId" @click="previewTable">
            {{ wf.preview }}
          </button>
          <button
            class="button primary"
            :disabled="!tableRecords.length || !!tablePreview?.blocked"
            @click="saveTable"
          >
            {{ wf.save }}
          </button>
          <span v-if="assigned" class="ph-count">{{ String(assigned.id).slice(0, 8) }}</span>
        </div>
        <template v-if="tableRecords.length">
          <div class="wf-metrics">
            <span>{{ tableRecords.length }}</span
            ><span>{{ wf.blocked }} {{ tablePreview?.blocked }}</span>
          </div>
          <div class="wf-scroll">
            <table class="wf-table">
              <thead>
                <tr>
                  <th>{{ wf.row }}</th>
                  <th v-for="field in fields.filter((key) => columns[key])" :key="field">
                    {{ workflowLabel(field) }}
                  </th>
                  <th>{{ wf.conflicts }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in tableRecords.slice(shownRows, shownRows + pageSize)"
                  :key="row.row"
                >
                  <td>{{ row.row }}</td>
                  <td v-for="field in fields.filter((key) => columns[key])" :key="field">
                    {{ row.raw[field] || '—' }}
                  </td>
                  <td>{{ row.issues.map(workflowLabel).join(' · ') || '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="wf-actions">
            <button class="button small" :disabled="!shownRows" @click="shownRows -= pageSize">
              {{ wf.previous }}
            </button>
            <button
              class="button small"
              :disabled="shownRows + pageSize >= tableRecords.length"
              @click="shownRows += pageSize"
            >
              {{ wf.next }}
            </button>
          </div>
        </template>
      </fieldset>
    </section>
    <section class="ph-card wf-wide">
      <header>
        <h2>{{ wf.compare }}</h2>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy || !layout">
        <div class="wf-fields">
          <label class="ph-field"
            ><span>{{ wf.comparePlot }}</span
            ><select v-model="plotId">
              <option value="">—</option>
              <option v-for="row in plots" :key="row.uid" :value="row.uid">{{ row.code }}</option>
            </select></label
          >
          <label
            v-for="observation in workbench.experimentObservations"
            :key="observation.id"
            class="ph-field"
          >
            <span>{{ observation.name }}</span
            ><select v-model="images[observation.id]">
              <option value="">—</option>
              <option
                v-for="image in phenotype.datasets[observation.id]"
                :key="image.id"
                :value="image.id"
              >
                {{ image.name }}
              </option>
            </select>
          </label>
        </div>
        <div class="wf-actions">
          <button
            class="button primary"
            :disabled="!plotId || Object.values(images).filter(Boolean).length < 2"
            @click="compare"
          >
            {{ wf.comparison }}
          </button>
          <button
            v-for="record in history.plot_comparison?.slice(0, 5)"
            :key="record.id"
            class="button small"
            @click="run(() => loadComparison(record.id))"
          >
            {{ record.data.name }} · {{ record.created_at.slice(0, 10) }}
          </button>
        </div>
        <div v-if="comparison" class="wf-evidence">
          <article v-for="(entry, index) in inputs" :key="entry.plot_id">
            <strong>{{ entry.name }} · {{ entry.date?.slice(0, 10) }}</strong>
            <small>{{ entry.dataset_name }}</small>
            <img v-if="previews[index]" :src="previews[index]!" :alt="entry.name" />
            <div v-else class="ph-empty">{{ wf.imageUnavailable }}</div>
            <button class="button small" @click="openWorkflowEntity('plot', entry.plot_id)">
              {{ wf.plot_code }}
            </button>
            <button
              v-for="row in entry.measurements"
              :key="row.id"
              class="button small"
              @click="openWorkflowEntity('measurement', row.id)"
            >
              {{ row.trait_label }} · {{ row.value ?? '—' }} {{ row.unit }}
            </button>
          </article>
        </div>
        <div v-if="comparison" class="wf-actions">
          <select v-model="reviewDecision" :aria-label="wf.compare">
            <option value="included">{{ wf.includes }}</option>
            <option value="excluded">{{ wf.excludes }}</option>
            <option value="needs_review">{{ wf.needsReview }}</option>
          </select>
          <input v-model="reviewReason" :aria-label="wf.reason" :placeholder="wf.reason" />
          <button class="button" :disabled="!reviewReason.trim()" @click="saveReview">
            {{ wf.save }}
          </button>
          <span
            v-for="row in history.boundary_review
              ?.filter((item) => item.data.comparison_id === comparison?.id)
              .slice(0, 1)"
            :key="row.id"
          >
            {{
              workflowLabel(
                row.data.decision === 'included'
                  ? 'includes'
                  : row.data.decision === 'excluded'
                    ? 'excludes'
                    : 'needsReview',
              )
            }}
          </span>
        </div>
      </fieldset>
    </section>
  </div>
</template>
