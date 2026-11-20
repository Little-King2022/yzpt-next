<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { usePhenotyping, type Measurement } from './data'
import { usePhenotypeView } from './state'
import { pt, qcLabel } from './zh-CN'
import { openWorkflowEntity, useWorkflowRecords, type WorkflowVersion } from './workflow-ui'
import { wf, workflowLabel } from './workflow-i18n'

const { workbench, context, experimentId, history, refresh } = useWorkflowRecords()
const phenotype = usePhenotyping()
const view = usePhenotypeView()
type Cell = {
  observation_id: string
  analysis_key: string
  job_id: string
  trait_label: string
  expected: number
  requested: number
  published: number
  missing: number
  valid: number
  excluded: number
  created_at: string
}
type BatchItem = Omit<components['schemas']['ReadinessItem'], 'state'> & {
  state: string
  job_id?: string
  message?: string
  published?: number
}
const matrix = ref<Cell[]>([])
const offset = ref(0)
const pageSize = 35
const selectedJobs = ref<string[]>([])
const preferFirst = ref(false)
const batch = ref<WorkflowVersion>()
const resultSet = ref('')
const resultSetDetails = ref<components['schemas']['ResultSetSummary']>()
const fieldBook = ref('')
const variable = ref('')
const fieldVariable = ref('')
const tolerance = ref(0)
const pairing = ref<WorkflowVersion>()
const rows = ref<Measurement[]>([])
const sourceJob = ref('')
const matchedRows = computed(() => rows.value.filter((row) => !flagged.value || row.qc.length))
const rowOffset = ref(0)
const flagged = ref(true)
const measurementId = ref('')
const reviewTarget = computed(() => rows.value.find((row) => row.id === measurementId.value))
const review = ref<components['schemas']['ReviewRequest']>({
  decision: 'excluded',
  reason: '',
  purpose: 'analysis',
})
const busy = ref(false)
const batchItems = computed(() => (batch.value?.data.items || []) as BatchItem[])
const retryable = new Set(['blocked', 'failed', 'canceled', 'cancelled', 'interrupted'])
const attemptKey = ref('')
const observationName = (id: string) =>
  workbench.experimentObservations.find((row) => row.id === id)?.name || id
const timestamp = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
const stateLabel = (state: string) =>
  ({
    pending: wf.pending,
    queued: '排队中',
    running: '运行中',
    succeeded: wf.published,
    blocked: wf.blocked,
    failed: '失败',
    cancelled: '已取消',
    canceled: '已取消',
    interrupted: '已中断',
  })[state] || workflowLabel(state)
const traits = computed(() =>
  Array.from(new Map(matrix.value.map((row) => [row.analysis_key, row.trait_label]))),
)

function run(action: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true
  return workbench.perform(action).finally(() => {
    busy.value = false
  })
}
let generation = 0
let batchGeneration = 0
async function reloadMatrix() {
  if (!experimentId.value) return
  const current = ++generation
  const result = unwrap(
    await api().GET('/api/v1/workflow/matrix', {
      params: { query: { experiment_id: experimentId.value } },
    }),
  )
  if (current === generation) matrix.value = result as unknown as Cell[]
}
async function openBatch(identifier: string) {
  const scope = context.value
  const current = ++batchGeneration
  const bound = identifier
  const result = unwrap(
    await api().GET('/api/v1/workflow/batch/{identifier}', {
      params: { path: { identifier: bound } },
    }),
  )
  if (scope === context.value && current === batchGeneration) batch.value = result
}
watch(
  context,
  () => {
    generation++
    matrix.value = []
    rows.value = []
    batch.value = pairing.value = undefined
    resultSetDetails.value = undefined
    selectedJobs.value = []
    sourceJob.value = resultSet.value = fieldBook.value = measurementId.value = ''
    offset.value = 0
    void workbench.perform(reloadMatrix)
  },
  { immediate: true },
)
watch(
  () => [view.tab, view.analysisId, view.referenceType, context.value] as const,
  ([tab, id, type], _, onCleanup) => {
    resultSetDetails.value = undefined
    if (tab !== 'workflowQc' || !id) return
    if (type !== 'phenotype_result_set') {
      void workbench.perform(() => openBatch(id))
      return
    }
    let current = true
    onCleanup(() => { current = false })
    void workbench.perform(async () => {
      const summary = unwrap(await api().GET('/api/v1/workflow/result-set/{identifier}', {
        params: { path: { identifier: id } },
      }))
      if (!current) return
      resultSetDetails.value = summary
      resultSet.value = summary.id
    })
  },
  { immediate: true },
)
watch(
  () => phenotype.revision,
  () => {
    if (view.tab !== 'workflowQc') return
    void workbench.perform(async () => {
      await reloadMatrix()
      if (batch.value) await openBatch(batch.value.id)
    })
  },
)
watch([flagged, sourceJob], () => {
  rowOffset.value = 0
  measurementId.value = ''
})

function loadJob(jobId: string) {
  return run(async () => {
    const scope = context.value
    const result = unwrap(
      await api().GET('/api/v1/phenotyping/measurements', {
        params: { query: { job_id: jobId } },
      }),
    )
    if (scope !== context.value) return
    sourceJob.value = jobId
    rows.value = result
  })
}
function retry() {
  if (!batch.value) return
  const identifier = batch.value.id
  return run(async () => {
    if (!attemptKey.value) attemptKey.value = crypto.randomUUID()
    const result = unwrap(
      await api().POST('/api/v1/workflow/batch/{identifier}/retry', {
        params: { path: { identifier }, header: { 'idempotency-key': attemptKey.value } },
      }),
    )
    attemptKey.value = ''
    if (batch.value?.id !== identifier) return
    batch.value = result
    await refresh()
  })
}
function resume() {
  if (!batch.value) return
  const identifier = batch.value.id
  return run(async () => {
    const result = unwrap(
      await api().POST('/api/v1/workflow/batch/{identifier}/resume', {
        params: { path: { identifier } },
      }),
    )
    if (batch.value?.id === identifier) batch.value = result
  })
}
function saveQuality() {
  const identifier = measurementId.value
  return run(async () => {
    unwrap(
      await api().POST('/api/v1/workflow/review/{measurement_id}', {
        params: { path: { measurement_id: identifier } },
        body: review.value,
      }),
    )
    if (measurementId.value === identifier) review.value.reason = ''
    await reloadMatrix()
  })
}
function saveSet() {
  const scope = context.value
  return run(async () => {
    const saved = unwrap(
      await api().POST('/api/v1/workflow/result-set', {
        body: {
          experiment_id: experimentId.value,
          job_ids: selectedJobs.value,
          conflict: preferFirst.value ? 'first' : 'reject',
        },
      }),
    )
    if (scope !== context.value) return
    resultSet.value = saved.id
    await refresh()
  })
}
function pair() {
  const scope = context.value
  return run(async () => {
    const saved = unwrap(
      await api().POST('/api/v1/workflow/field-pairing', {
        body: {
          field_book_id: fieldBook.value,
          result_set_id: resultSet.value,
          variable_id: variable.value,
          field_variable_id: fieldVariable.value,
          tolerance_days: tolerance.value,
          aggregation: 'mean',
        },
      }),
    )
    if (scope === context.value) pairing.value = saved
  })
}
</script>

<template>
  <div class="ph-stack">
    <section v-if="resultSetDetails" class="ph-card focused-result-set">
      <header>
        <h2>{{ wf.resultSet }} · {{ timestamp(resultSetDetails.created_at) }}</h2>
        <span class="ph-count">{{ wf.measurement }} {{ resultSetDetails.measurement_count }}</span>
      </header>
      <div class="ph-card-content ph-stack">
        <div v-for="row in resultSetDetails.observations" :key="row.id" class="wf-actions">
          <strong>{{ row.name || wf.sourceUnavailable }}</strong>
          <span class="ph-count">{{ wf.measurement }} {{ row.count }}</span>
        </div>
        <div v-if="resultSetDetails.conflict_count" class="wf-actions">
          <span>{{ wf.overlapCount }} {{ resultSetDetails.conflict_count }}</span>
        </div>
        <div class="wf-actions">
          <strong>{{ wf.sourceJobs }}</strong>
          <template v-for="job in resultSetDetails.jobs" :key="job.id">
            <button
              v-if="job.title"
              type="button"
              class="button small"
              @click="openWorkflowEntity('job', job.id)"
            >{{ job.title }}</button>
            <span v-else>{{ wf.sourceUnavailable }}</span>
          </template>
        </div>
      </div>
    </section>
    <section class="ph-card">
      <header>
        <h2>{{ wf.batch }}</h2>
        <span class="ph-count">{{ history.measurement_batch?.length ?? 0 }}</span>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy">
        <div class="wf-actions">
          <select
            :value="batch?.id || ''"
            :aria-label="wf.batch"
            @change="run(() => openBatch(($event.target as HTMLSelectElement).value))"
          >
            <option value="" disabled>—</option>
            <option v-for="row in history.measurement_batch" :key="row.id" :value="row.id">
              {{ row.created_at.slice(0, 19) }} · {{ row.id.slice(0, 8) }}
            </option>
          </select>
          <button
            class="button small"
            :disabled="!batch"
            @click="batch && run(() => openBatch(batch!.id))"
          >
            {{ pt('refresh') }}
          </button>
          <button
            class="button small"
            :disabled="!batchItems.some((row) => retryable.has(row.state))"
            @click="retry"
          >
            {{ wf.retry }}
          </button>
          <button
            v-if="batchItems.some((row) => row.state === 'pending')"
            class="button small"
            @click="resume"
          >
            {{ wf.continueBatch }}
          </button>
        </div>
        <div v-for="item in batchItems" :key="item.observation_id" class="wf-actions">
          <strong>{{ observationName(item.observation_id) }}</strong
          ><span class="ph-count">{{ stateLabel(item.state) }}</span>
          <span>{{ wf.published }} {{ item.published ?? 0 }}</span
          ><span>{{ item.reason || item.message }}</span>
          <button
            v-if="item.job_id"
            class="button small"
            @click="
              openWorkflowEntity(
                item.state === 'succeeded' ? 'measurement_job' : 'job',
                item.job_id,
              )
            "
          >
            {{ pt('viewJobs') }}
          </button>
        </div>
      </fieldset>
    </section>
    <section class="ph-card">
      <header>
        <h2>{{ wf.matrix }}</h2>
        <span class="ph-count">{{ matrix.length }}</span>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy">
        <div v-if="!matrix.length" class="ph-empty">{{ wf.empty }}</div>
        <div v-else class="wf-scroll">
          <table class="wf-table">
            <thead>
              <tr>
                <th>{{ wf.observations }}</th>
                <th>{{ pt('traits') }}</th>
                <th>{{ wf.batch }}</th>
                <th>{{ wf.expected }}</th>
                <th>{{ wf.requested }}</th>
                <th>{{ wf.published }}</th>
                <th>{{ wf.valid }}</th>
                <th>{{ wf.missing }}</th>
                <th>{{ wf.excluded }}</th>
                <th>{{ wf.resultSet }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in matrix.slice(offset, offset + pageSize)"
                :key="`${row.job_id}:${row.analysis_key}`"
              >
                <td>{{ observationName(row.observation_id) }}</td>
                <td>{{ row.trait_label }}</td>
                <td>
                  <button class="button small" @click="loadJob(row.job_id)">
                    {{ row.job_id.slice(0, 8) }}
                  </button>
                </td>
                <td>{{ row.expected }}</td>
                <td>{{ row.requested }}</td>
                <td>{{ row.published }}</td>
                <td>{{ row.valid }}</td>
                <td>{{ row.missing }}</td>
                <td>{{ row.excluded }}</td>
                <td>
                  <input
                    v-model="selectedJobs"
                    type="checkbox"
                    :value="row.job_id"
                    :aria-label="`${wf.sourceJobs} ${row.job_id.slice(0, 8)}`"
                  />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="matrix.length" class="wf-actions">
          <button class="button small" :disabled="offset === 0" @click="offset -= pageSize">
            {{ wf.previous }}
          </button>
          <button
            class="button small"
            :disabled="offset + pageSize >= matrix.length"
            @click="offset += pageSize"
          >
            {{ wf.next }}
          </button>
          <label class="ph-check"
            ><input v-model="preferFirst" type="checkbox" />{{ wf.jobOrder }}</label
          >
          <button class="button" :disabled="!selectedJobs.length" @click="saveSet">
            {{ wf.save }} · {{ wf.resultSet }} ({{ selectedJobs.length }})
          </button>
        </div>
      </fieldset>
    </section>
    <section v-if="sourceJob" class="ph-card">
      <header>
        <h2>{{ wf.review }}</h2>
        <span class="ph-count">{{ matchedRows.length }}</span>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy">
        <label class="ph-check"
          ><input v-model="flagged" type="checkbox" />{{ wf.conflicts }}</label
        >
        <div
          v-for="row in matchedRows.slice(rowOffset, rowOffset + pageSize)"
          :key="row.id"
          class="wf-actions"
        >
          <button
            class="button small"
            :class="{ primary: measurementId === row.id }"
            @click="measurementId = row.id"
          >
            {{ row.plot_code }} · {{ row.trait_label }} · {{ row.value ?? '—' }} {{ row.unit }}
          </button>
          <span>{{ row.qc.map(qcLabel).join(' · ') }}</span>
        </div>
        <div class="wf-actions">
          <button class="button small" :disabled="rowOffset === 0" @click="rowOffset -= pageSize">
            {{ wf.previous }}
          </button>
          <button
            class="button small"
            :disabled="rowOffset + pageSize >= matchedRows.length"
            @click="rowOffset += pageSize"
          >
            {{ wf.next }}
          </button>
        </div>
        <div v-if="reviewTarget" class="wf-actions">
          <button class="button" @click="openWorkflowEntity('measurement', reviewTarget.id)">
            {{ wf.evidence }}
          </button>
          <select v-model="review.purpose" :aria-label="pt('scope')">
            <option value="analysis">{{ wf.analysisPurpose }}</option>
            <option value="selection">{{ wf.selectionPurpose }}</option>
          </select>
          <select v-model="review.decision" :aria-label="wf.review">
            <option value="included">{{ wf.includes }}</option>
            <option value="excluded">{{ wf.excludes }}</option>
            <option value="needs_review">{{ wf.needsReview }}</option>
          </select>
          <input v-model="review.reason" :placeholder="wf.reason" :aria-label="wf.reason" />
          <button class="button primary" :disabled="!review.reason.trim()" @click="saveQuality">
            {{ wf.save }}
          </button>
        </div>
      </fieldset>
    </section>
    <section class="ph-card">
      <header>
        <h2>{{ wf.pairing }}</h2>
      </header>
      <fieldset class="ph-card-content ph-stack" :disabled="busy">
        <div class="wf-fields">
          <label class="ph-field"
            ><span>{{ wf.resultSet }}</span
            ><select v-model="resultSet">
              <option value="">—</option>
              <option v-for="row in history.phenotype_result_set" :key="row.id" :value="row.id">
                {{ timestamp(row.created_at) }}
              </option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.fieldBook }}</span
            ><select v-model="fieldBook">
              <option value="">—</option>
              <option v-for="row in history.field_book" :key="row.id" :value="row.id">
                {{ row.created_at.slice(0, 19) }}
              </option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ pt('traits') }}</span
            ><select v-model="variable">
              <option value="">—</option>
              <option v-for="[key, label] in traits" :key="key" :value="key">
                {{ label }} · {{ key.slice(-8) }}
              </option>
            </select></label
          >
          <label class="ph-field"
            ><span>{{ wf.variable_id }}</span
            ><input v-model="fieldVariable"
          /></label>
          <label class="ph-field"
            ><span>{{ wf.tolerance }}</span
            ><input v-model.number="tolerance" type="number" min="0" max="365"
          /></label>
        </div>
        <button
          class="button primary"
          :disabled="!fieldBook || !resultSet || !variable || !fieldVariable.trim()"
          @click="pair"
        >
          {{ wf.pairing }}
        </button>
        <div v-if="pairing" class="wf-metrics">
          <span>{{ wf.matched }} {{ pairing.data.n }}</span
          ><span>{{ wf.validPlots }} {{ pairing.data.independent_plots }}</span>
          <span>MAE {{ pairing.data.mae ?? '—' }}</span
          ><span>RMSE {{ pairing.data.rmse ?? '—' }}</span>
        </div>
      </fieldset>
    </section>
  </div>
</template>
