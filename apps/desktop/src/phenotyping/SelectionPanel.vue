<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { usePhenotyping } from './data'
import { usePhenotypeView } from './state'
import { numberLabel, pt } from './zh-CN'
import { openWorkflowEntity, useWorkflowRecords, type WorkflowVersion } from './workflow-ui'
import { wf, workflowLabel } from './workflow-i18n'

const { workbench, context, experimentId, history, refresh } = useWorkflowRecords()
const phenotype = usePhenotyping()
const view = usePhenotypeView()
type Rule = components['schemas']['SelectionRule']
type Decision = components['schemas']['DecisionRequest']['decision']
type Evidence = {
  plot_id: string
  observation_id?: string
  plot_code: string
  replicate: string | null
  block: string | null
  value: number | null
  included: boolean
  measurement_id: string | null
  reasons: string[]
}
type Summary = {
  mean: number | null
  sd: number | null
  n: number
  independent_replicates: number | null
  missing: number
  excluded: number
  control_delta: number | null
  control_relative: number | null
  rows: Evidence[]
}
type Entry = {
  id: string
  label: string
  date: string
  treatment: string | null
  observation_id: string
  growth_stage?: string | null
  decision: Decision
  reasons: { code: string; trait: string }[]
  traits: Record<string, Summary>
}
const rules = ref<Rule[]>([{ trait: '', direction: 'higher' }])
const title = ref('')
const unit = ref<components['schemas']['SelectionRequest']['unit']>('material')
const missing = ref<components['schemas']['SelectionRequest']['missing']>('review')
const sortTrait = ref('')
const axis = ref<components['schemas']['SelectionRequest']['comparison_axis']>('observation')
const materials = ref<{ id: string; name: string; external_id: string; check: boolean }[]>([])
const materialIds = ref<string[]>([])
const control = ref('')
const resultSet = ref('')
const previous = ref('')
const observationIds = ref<string[]>([])
const selected = ref<WorkflowVersion>()
const selectedReport = ref<components['schemas']['ReportView']>()
const reports = computed(() =>
  phenotype.reports.filter((report) => report.selection_ids?.includes(selected.value?.id || '')),
)
const offset = ref(0)
const pageSize = 30
const entries = computed(() => (selected.value?.data.entries || []) as Entry[])
const labels = computed(() => (selected.value?.data.labels || {}) as Record<string, string>)
const revisions = computed(
  () => (selected.value?.data.decisions || {}) as Record<string, WorkflowVersion>,
)
const total = computed(() => Number(selected.value?.data.total || 0))
const busy = ref(false)
const reasons = ref<Record<string, string>>({})
const decisions = ref<Record<string, Decision>>({})
const loadedId = ref('')
const reportId = ref('')
const order: Decision[] = ['candidate', 'keep', 'reject', 'review']
const decisionLabel = (decision: Decision) =>
  decision === 'review' ? wf.needsReviewDecision : wf[decision]
const obsName = (id: string) =>
  workbench.experimentObservations.find((row) => row.id === id)?.name || id
const jobKey = ref('')
let generation = 0

function run(action: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true
  return workbench.perform(action).finally(() => {
    busy.value = false
  })
}
async function open(identifier: string, page = 0) {
  const current = ++generation
  const scope = context.value
  const result = unwrap(
    await api().GET('/api/v1/workflow/selection/{identifier}', {
      params: { path: { identifier }, query: { offset: page, limit: pageSize } },
    }),
  )
  if (current !== generation || scope !== context.value) return
  if (loadedId.value !== identifier) {
    selectedReport.value = undefined
    reportId.value = ''
  }
  loadedId.value = identifier
  selected.value = result
  offset.value = page
  jobKey.value = ''
}
async function showReport(identifier: string) {
  const scope = context.value
  selectedReport.value = undefined
  reportId.value = identifier
  const report = unwrap(
    await api().GET('/api/v1/reports/{report_id}', {
      params: { path: { report_id: identifier } },
    }),
  )
  if (context.value === scope && reportId.value === identifier) selectedReport.value = report
}
watch(
  context,
  () => {
    generation++
    observationIds.value = workbench.observationId ? [workbench.observationId] : []
    selected.value = selectedReport.value = undefined
    loadedId.value = resultSet.value = previous.value = sortTrait.value = reportId.value = ''
    rules.value = [{ trait: '', direction: 'higher' }]
    reasons.value = {}
    decisions.value = {}
    materialIds.value = []
    control.value = ''
    axis.value = 'observation'
  },
  { immediate: true },
)
watch(() => [experimentId.value, history.value.trial_assignment?.[0]?.id], (_, _old, cleanup) => {
  materials.value = []
  if (!experimentId.value) return
  let active = true
  cleanup(() => { active = false })
  void workbench.perform(async () => {
    const rows = unwrap(await api().GET('/api/v1/workflow/design/materials', {
      params: { query: { experiment_id: experimentId.value } },
    }))
    if (active) materials.value = rows as unknown as typeof materials.value
  })
}, { immediate: true })
watch(
  () => [view.tab, view.analysisId, view.reportId],
  () => {
    if (view.tab !== 'selection' || !view.analysisId) return
    void workbench.perform(async () => {
      await open(view.analysisId)
      if (view.reportId) await showReport(view.reportId)
    })
  },
  { immediate: true },
)
function create() {
  const scope = context.value
  return run(async () => {
    const saved = unwrap(
      await api().POST('/api/v1/workflow/selection', {
        body: {
          title: title.value,
          observation_ids: observationIds.value,
          comparison_axis: axis.value,
          unit: unit.value,
          material_ids: unit.value === 'material' ? materialIds.value : [],
          control_material_id: unit.value === 'material' ? control.value || null : null,
          missing: missing.value,
          sort_trait: sortTrait.value || null,
          result_set_id: resultSet.value || null,
          previous_id: previous.value || null,
          rules: rules.value,
        },
      }),
    )
    if (scope !== context.value) return
    await open(saved.id)
    await refresh()
  })
}
function record(entry: Entry) {
  if (!selected.value || !reasons.value[entry.id]?.trim()) return
  const identifier = selected.value.id
  return run(async () => {
    unwrap(
      await api().POST('/api/v1/workflow/selection/{identifier}/decision', {
        params: { path: { identifier } },
        body: {
          entry_id: entry.id,
          decision:
            decisions.value[entry.id] ||
            (revisions.value[entry.id]?.data.decision as Decision) ||
            entry.decision,
          reason: reasons.value[entry.id],
          previous_id: revisions.value[entry.id]?.id || null,
        },
      }),
    )
    if (selected.value?.id !== identifier) return
    delete reasons.value[entry.id]
    delete decisions.value[entry.id]
    await open(identifier, offset.value)
  })
}
function generateReport() {
  if (!selected.value) return
  const identifier = selected.value.id
  return run(async () => {
    if (!jobKey.value) jobKey.value = crypto.randomUUID()
    const job = unwrap(
      await api().POST('/api/v1/reports', {
        body: { title: String(selected.value?.data.name), selection_ids: [identifier] },
        headers: { 'Idempotency-Key': jobKey.value },
      }),
    )
    jobKey.value = ''
    await openWorkflowEntity('job', job.id)
  })
}
function reveal(file: string) {
  const workspacePath = workbench.workspace.path
  if (workspacePath) return workbench.perform(() => window.yzpt.shell.showResult(workspacePath, file))
}
</script>

<template>
  <div class="ph-stack">
    <section class="ph-card">
      <header>
        <h2>{{ wf.selection }}</h2>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy || !experimentId">
        <div class="wf-fields">
          <label class="ph-field"
            ><span>{{ wf.selectionName }}</span
            ><input v-model="title" :maxlength="120"
          /></label>
          <label class="ph-field"
            ><span>{{ wf.selectionUnit }}</span
            ><select v-model="unit">
              <option value="material">{{ wf.material }}</option>
              <option value="plot">{{ wf.plot }}</option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.missingPolicy }}</span
            ><select v-model="missing">
              <option value="review">{{ wf.needsReview }}</option>
              <option value="exclude">{{ wf.excludes }}</option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.comparisonAxis }}</span>
            <select v-model="axis">
              <option value="observation">{{ wf.dateAxis }}</option>
              <option value="growth_stage">{{ wf.stageAxis }}</option>
            </select>
          </label>
          <label v-if="unit === 'material' && materials.some((item) => item.check)" class="ph-field"
            ><span>{{ wf.control }}</span>
            <select v-model="control">
              <option value="">{{ wf.autoControl }}</option>
              <option v-for="item in materials.filter((row) => row.check)" :key="item.id" :value="item.id">
                {{ item.name }} · {{ item.external_id }}
              </option>
            </select>
          </label>
          <label class="ph-field"
            ><span>{{ wf.resultSet }}</span
            ><select v-model="resultSet">
              <option value="">—</option>
              <option v-for="row in history.phenotype_result_set" :key="row.id" :value="row.id">
                {{ row.created_at.slice(0, 19) }}
              </option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.previousVersion }}</span
            ><select v-model="previous">
              <option value="">—</option>
              <option v-for="row in history.selection_set" :key="row.id" :value="row.id">
                {{ row.data.name }} · {{ row.created_at.slice(0, 19) }}
              </option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.sortTrait }}</span
            ><select v-model="sortTrait">
              <option value="">{{ wf.noSort }}</option>
              <option
                v-for="rule in rules.filter((item) => item.trait)"
                :key="rule.trait"
                :value="rule.trait"
              >
                {{ phenotype.labels[rule.trait] || rule.trait }}
              </option>
            </select></label
          >
        </div>
        <details v-if="unit === 'material' && materials.length">
          <summary>{{ wf.materialScope }} · {{ materialIds.length || materials.length }}</summary>
          <div class="wf-fields">
            <label v-for="item in materials" :key="item.id" class="ph-check">
              <input v-model="materialIds" type="checkbox" :value="item.id" />
              {{ item.name }} · {{ item.external_id }}
            </label>
          </div>
        </details>
        <div class="wf-actions" :aria-label="wf.observations">
          <label
            v-for="observation in workbench.experimentObservations"
            :key="observation.id"
            class="ph-check"
          >
            <input v-model="observationIds" type="checkbox" :value="observation.id" />{{
              observation.name
            }}
          </label>
        </div>
        <div v-for="(rule, index) in rules" :key="index" class="wf-fields wf-rule">
          <label class="ph-field"
            ><span>{{ pt('traits') }}</span
            ><select v-model="rule.trait">
              <option value="">—</option>
              <option v-for="row in phenotype.allTraitOptions" :key="row.value" :value="row.value">
                {{ row.label }} · {{ row.unit }}
              </option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.selectionPreference }}</span
            ><select v-model="rule.direction">
              <option value="higher">{{ wf.higher }}</option>
              <option value="lower">{{ wf.lower }}</option>
              <option value="range">{{ wf.range }}</option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.min }}</span
            ><input
              :value="rule.minimum ?? ''"
              type="number"
              step="any"
              @input="
                rule.minimum =
                  ($event.target as HTMLInputElement).value === ''
                    ? null
                    : ($event.target as HTMLInputElement).valueAsNumber
              "
          /></label>
          <label class="ph-field"
            ><span>{{ wf.max }}</span
            ><input
              :value="rule.maximum ?? ''"
              type="number"
              step="any"
              @input="
                rule.maximum =
                  ($event.target as HTMLInputElement).value === ''
                    ? null
                    : ($event.target as HTMLInputElement).valueAsNumber
              "
          /></label>
          <button v-if="rules.length > 1" class="button small" @click="rules.splice(index, 1)">
            {{ wf.remove }}
          </button>
        </div>
        <div class="wf-actions">
          <button
            class="button"
            :disabled="rules.length >= 30"
            @click="rules.push({ trait: '', direction: 'higher' })"
          >
            {{ wf.addRule }}
          </button>
          <button
            class="button primary"
            :disabled="!observationIds.length || rules.some((rule) => !rule.trait)"
            @click="create"
          >
            {{ wf.newSelection }}
          </button>
        </div>
      </fieldset>
    </section>
    <section class="ph-card" v-if="history.selection_set?.length || selected">
      <header>
        <h2>{{ selected?.data.name || wf.selection }}</h2>
        <span class="ph-count">{{ total }}</span>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy">
        <div class="wf-actions">
          <select
            :value="loadedId"
            :aria-label="wf.selection"
            @change="run(() => open(($event.target as HTMLSelectElement).value))"
          >
            <option value="" disabled>—</option>
            <option v-for="row in history.selection_set" :key="row.id" :value="row.id">
              {{ row.data.name }} · {{ row.created_at.slice(0, 19) }}
            </option>
          </select>
          <button v-if="selected" class="button" @click="generateReport">{{ wf.report }}</button>
          <button
            v-for="report in reports"
            :key="report.id"
            class="button small"
            @click="run(() => showReport(report.id))"
          >
            {{ report.title }} · {{ report.created_at.slice(0, 16) }}
          </button>
        </div>
        <div v-if="selectedReport" class="wf-actions">
          <strong>{{ wf.exports }}</strong>
          <button
            v-for="file in selectedReport.files"
            :key="file"
            class="button small"
            @click="reveal(file)"
          >
            {{ file.split('/').at(-1) }}
          </button>
        </div>
        <details v-for="entry in entries" :key="entry.id" class="wf-entry">
          <summary>
            <strong>{{ entry.label }}</strong
            ><span>{{ entry.growth_stage || `${obsName(entry.observation_id)} · ${entry.date.slice(0, 10)}` }}</span>
            <span>{{ entry.treatment || '—' }}</span
            ><span class="ph-count">{{
              decisionLabel((revisions[entry.id]?.data.decision as Decision) || entry.decision)
            }}</span>
            <small v-for="[trait, value] in Object.entries(entry.traits)" :key="trait"
              >{{ labels[trait] || trait }} · {{ numberLabel(value.mean) }}</small
            >
          </summary>
          <div class="ph-stack wf-entry-content">
            <div
              v-for="[trait, value] in Object.entries(entry.traits)"
              :key="trait"
              class="ph-stack"
            >
              <strong>{{ labels[trait] || trait }}</strong>
              <div class="wf-metrics">
                <span>{{ wf.validPlots }} {{ value.n }}</span
                ><span>{{ wf.repeats }} {{ value.independent_replicates ?? '—' }}</span>
                <span>{{ wf.std }} {{ numberLabel(value.sd) }}</span
                ><span>{{ wf.missing }} {{ value.missing }}</span>
                <span>{{ wf.excluded }} {{ value.excluded }}</span
                ><span>{{ wf.delta }} {{ numberLabel(value.control_delta) }}</span>
              </div>
              <table class="wf-table">
                <thead>
                  <tr>
                    <th>{{ wf.plot_code }}</th>
                    <th>{{ wf.replicate }}</th>
                    <th>{{ wf.block }}</th>
                    <th>{{ wf.value }}</th>
                    <th>{{ wf.reason }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in value.rows" :key="row.plot_id">
                    <td>
                      <button
                        class="button small"
                        @click="
                          openWorkflowEntity(
                            row.measurement_id ? 'measurement' : 'plot',
                            row.measurement_id || row.plot_id,
                          )
                        "
                      >
                        {{ row.plot_code }}<template v-if="entry.growth_stage && row.observation_id"> · {{ obsName(row.observation_id) }}</template>
                      </button>
                    </td>
                    <td>{{ row.replicate || '—' }}</td>
                    <td>{{ row.block || '—' }}</td>
                    <td>{{ numberLabel(row.value) }}</td>
                    <td>{{ row.reasons.map(workflowLabel).join(' · ') || '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <span v-if="entry.reasons.length">{{
              entry.reasons.map((reason) => workflowLabel(reason.code)).join(' · ')
            }}</span>
            <span v-if="revisions[entry.id]">{{ revisions[entry.id].data.reason }}</span>
            <div class="wf-actions">
              <select
                :aria-label="wf.selection"
                :value="decisions[entry.id] || revisions[entry.id]?.data.decision || entry.decision"
                @change="
                  decisions[entry.id] = ($event.target as HTMLSelectElement).value as Decision
                "
              >
                <option v-for="status in order" :key="status" :value="status">
                  {{ decisionLabel(status) }}
                </option>
              </select>
              <input v-model="reasons[entry.id]" :aria-label="wf.reason" :placeholder="wf.reason" />
              <button class="button" :disabled="!reasons[entry.id]?.trim()" @click="record(entry)">
                {{ wf.save }}
              </button>
            </div>
          </div>
        </details>
        <div v-if="selected" class="wf-actions">
          <button
            class="button small"
            :disabled="offset === 0"
            @click="run(() => open(loadedId, offset - pageSize))"
          >
            {{ wf.previous }}
          </button>
          <span
            >{{ total ? offset + 1 : 0 }}–{{ Math.min(offset + pageSize, total) }} /
            {{ total }}</span
          >
          <button
            class="button small"
            :disabled="offset + pageSize >= total"
            @click="run(() => open(loadedId, offset + pageSize))"
          >
            {{ wf.next }}
          </button>
        </div>
      </fieldset>
    </section>
  </div>
</template>
