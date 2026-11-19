<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import Icon from '../app/Icon.vue'
import { fullTime } from '../agentic/time'
import YNumber from '../ui/YNumber.vue'
import YSelect from '../ui/YSelect.vue'
import { downloadCsv } from './export'
import { pc, pcNumber } from './pointcloud.zh-CN'

type RecordView = components['schemas']['Record']
type Request = components['schemas']['PointCloudRequest']
type Result = components['schemas']['PointCloudResult']
type Input = components['schemas']['PointCloudInputView']
type Job = components['schemas']['JobView']
const props = defineProps<{
  observationId: string
  datasets?: RecordView[]
  workspacePath?: string
  resultId?: string
}>()
const emit = defineEmits<{
  submitted: [job: Job]
  result: [value: Result]
  error: [message: string]
}>()
const sources = ref<RecordView[]>([]),
  results = ref<Result[]>([]),
  selected = ref(''),
  source = ref('')
const input = ref<Input | null>(null),
  unit = ref<Request['coordinate_unit'] | ''>(''),
  unitSource = ref('')
const plotId = ref(''),
  plots = ref<{ value: string; label: string }[]>([]),
  error = ref('')
const busy = ref(false),
  job = ref<Job | null>(null),
  leafId = ref('')
const form = reactive({
  voxel: 3,
  cluster: 15,
  connection: 20,
  width: 15,
  iterations: 20,
  neighbors: 8,
  top: 0.3,
  target: 20000,
  maxLeaves: undefined as number | undefined,
})
const roi = reactive({ enabled: false, values: Array<number | undefined>(6).fill(undefined) })
let generation = 0,
  refreshRevision = 0,
  timer: ReturnType<typeof setTimeout> | undefined
let locatedTarget = ''
const pendingKeys = new Map<string, string>()
const activeResult = computed(
  () => results.value.find((value) => value.id === selected.value) || null,
)
const sourceOptions = computed(() =>
  sources.value.map((value) => ({ value: value.id, label: value.name })),
)
const plotOptions = computed(() => [{ value: '', label: pc('noPlot') }, ...plots.value])
const resultOptions = computed(() =>
  results.value.map((value) => ({
    value: value.id,
    label: `${fullTime(value.created_at)} · ${pcNumber(value.leaf_count, 0)}`,
  })),
)
const unitOptions = [
  { value: 'm', label: pc('meters') },
  { value: 'cm', label: pc('centimeters') },
  { value: 'mm', label: pc('millimeters') },
]
const running = computed(() => !!job.value && ['running', 'queued'].includes(job.value.state))
const ready = computed(
  () =>
    !!props.observationId &&
    !!source.value &&
    !!unit.value &&
    !busy.value &&
    !running.value &&
    (!roi.enabled ||
      (roi.values.every((value) => value !== undefined) &&
        roi.values.slice(0, 3).every((value, index) => value! < roi.values[index + 3]!))),
)
const paths = computed(() => {
  const leaves = activeResult.value?.leaves || [],
    points = leaves.flatMap((leaf) => leaf.path)
  if (!points.length) return []
  const xs = points.map((point) => point[0]),
    zs = points.map((point) => point[2])
  const minX = Math.min(...xs),
    maxX = Math.max(...xs),
    minZ = Math.min(...zs),
    maxZ = Math.max(...zs)
  const scale = Math.min(430 / Math.max(maxX - minX, 1e-6), 230 / Math.max(maxZ - minZ, 1e-6))
  return leaves.map((leaf, index) => ({
    id: leaf.id,
    color: ['#278e75', '#4989a6', '#a77b37', '#8272ac'][index % 4],
    points: leaf.path
      .map((point) => `${35 + (point[0] - minX) * scale},${265 - (point[2] - minZ) * scale}`)
      .join(' '),
  }))
})
function fail(value: unknown) {
  error.value = value instanceof Error ? value.message : String(value)
  emit('error', error.value)
}
async function refresh() {
  if (!props.observationId) return
  const current = generation,
    observation = props.observationId,
    revision = ++refreshRevision
  const [datasets, values, collection] = await Promise.all([
    props.datasets
      ? Promise.resolve(props.datasets)
      : api()
          .GET('/api/v1/datasets', { params: { query: { observation_id: observation } } })
          .then(unwrap),
    api()
      .GET('/api/v1/pointcloud/traits', { params: { query: { observation_id: observation } } })
      .then(unwrap),
    api()
      .GET('/api/v1/plots', { params: { query: { observation_id: observation } } })
      .then(unwrap),
  ])
  if (current !== generation || revision !== refreshRevision) return
  sources.value = datasets.filter((value) => value.data.kind === 'pointcloud')
  results.value = [...values].reverse()
  if (!sources.value.some((value) => value.id === source.value))
    source.value = sources.value.length === 1 ? sources.value[0].id : ''
  if (
    props.resultId &&
    props.resultId !== locatedTarget &&
    results.value.some((value) => value.id === props.resultId)
  ) {
    selected.value = props.resultId
    locatedTarget = props.resultId
  } else if (!results.value.some((value) => value.id === selected.value))
    selected.value = results.value[0]?.id || ''
  plots.value = collection.features
    .filter((value) => value.id)
    .map((value) => ({
      value: String(value.id),
      label: String(value.properties?.plot_code || value.id),
    }))
}
async function poll(identifier: string, current: number, importing = false) {
  if (timer) clearTimeout(timer)
  try {
    const jobs = unwrap(await api().GET('/api/v1/jobs'))
    if (current !== generation) return
    const value = jobs.find((item) => item.id === identifier)
    if (!value) return
    job.value = value
    if (['queued', 'running'].includes(value.state))
      timer = setTimeout(() => {
        void poll(identifier, current, importing)
      }, 1000)
    else if (value.state === 'succeeded') {
      await refresh()
      if (importing && value.result?.dataset_id) source.value = value.result.dataset_id
      if (!importing && value.result?.pointcloud_result_id) {
        selected.value = value.result.pointcloud_result_id
        const result = results.value.find((item) => item.id === selected.value)
        if (result) emit('result', result)
      }
    } else if (value.state === 'failed') error.value = value.message
  } catch (value) {
    fail(value)
  }
}
async function importCloud() {
  if (!props.observationId || running.value) return
  try {
    const observation = props.observationId,
      current = generation
    const files = await window.yzpt.dialogs.open('pointcloud')
    if (!files[0] || current !== generation) return
    const value = unwrap(
      await api().POST('/api/v1/datasets:import', {
        body: { path: files[0], kind: 'pointcloud', observation_id: observation },
      }),
    )
    if (current !== generation) return
    job.value = value
    emit('submitted', value)
    void poll(value.id, current, true)
  } catch (value) {
    fail(value)
  }
}
async function submit() {
  if (!ready.value || !unit.value) return
  busy.value = true
  error.value = ''
  const current = generation
  try {
    const body: Request = {
      observation_id: props.observationId,
      dataset_id: source.value,
      coordinate_unit: unit.value,
      unit_source: unitSource.value.trim() || 'user_declared',
      plot_id: plotId.value || null,
      bounds: roi.enabled ? roi.values.map((value) => value!) : null,
      voxel_size_mm: form.voxel,
      cluster_eps_mm: form.cluster,
      connection_radius_mm: form.connection,
      width_radius_mm: form.width,
      top_z_ratio: form.top,
      contraction_iterations: form.iterations,
      contraction_factor: 0.5,
      neighbors: form.neighbors,
      target_points: form.target,
      min_component_points: 20,
      max_leaves: form.maxLeaves || null,
      title: '',
      association_source: plotId.value ? 'user_confirmed' : null,
    }
    const signature = JSON.stringify(body)
    if (!pendingKeys.has(signature)) pendingKeys.set(signature, crypto.randomUUID())
    const value = unwrap(
      await api().POST('/api/v1/pointcloud/traits', {
        body,
        headers: { 'Idempotency-Key': pendingKeys.get(signature)! },
      }),
    )
    pendingKeys.delete(signature)
    if (current !== generation) return
    job.value = value
    emit('submitted', value)
    void poll(value.id, current)
  } catch (value) {
    fail(value)
  } finally {
    if (current === generation) busy.value = false
  }
}
async function cancel() {
  if (!job.value) return
  try {
    job.value = unwrap(
      await api().POST('/api/v1/jobs/{identifier}:cancel', {
        params: { path: { identifier: job.value.id } },
      }),
    )
  } catch (value) {
    fail(value)
  }
}
function exportRows() {
  if (!activeResult.value) return
  downloadCsv('pointcloud-leaves.csv', [
    [
      pc('candidateId'),
      `${pc('lengthShort')} (mm)`,
      `${pc('straight')} (mm)`,
      `${pc('widthShort')} (mm)`,
      `${pc('angleShort')} (°)`,
    ],
    ...activeResult.value.leaves.map((leaf) => [
      leaf.id,
      leaf.length_arc_mm,
      leaf.length_straight_mm,
      leaf.width_mm,
      leaf.angle_vertical_deg,
    ]),
  ])
}
function applyFullBounds() {
  if (!input.value?.bounds) return
  roi.values = [...input.value.bounds]
  roi.enabled = true
}
async function showFile(file: string) {
  if (!props.workspacePath) return
  try {
    await window.yzpt.shell.showResult(props.workspacePath, file)
  } catch (reason) {
    emit('error', reason instanceof Error ? reason.message : String(reason))
  }
}
watch(
  () => `${props.workspacePath || ''}:${props.observationId}`,
  () => {
    generation++
    if (timer) clearTimeout(timer)
    source.value = ''
    selected.value = ''
    locatedTarget = ''
    plotId.value = ''
    unit.value = ''
    unitSource.value = ''
    input.value = null
    results.value = []
    sources.value = []
    error.value = ''
    job.value = null
    busy.value = false
    void refresh().catch(fail)
  },
  { immediate: true },
)
watch(
  () => props.datasets,
  () => {
    void refresh().catch(fail)
  },
)
watch(source, async (identifier) => {
  input.value = null
  unit.value = ''
  unitSource.value = ''
  roi.enabled = false
  if (!identifier) return
  const current = generation
  try {
    const value = unwrap(
      await api().GET('/api/v1/pointcloud/inputs/{dataset_id}', {
        params: { path: { dataset_id: identifier } },
      }),
    )
    if (current === generation && identifier === source.value) input.value = value
  } catch (value) {
    fail(value)
  }
})
watch(selected, () => {
  leafId.value = ''
})
watch(
  () => props.resultId,
  (id) => {
    if (!id) {
      locatedTarget = ''
      return
    }
    if (id !== locatedTarget && results.value.some((result) => result.id === id)) {
      selected.value = id
      locatedTarget = id
    }
  },
)
onBeforeUnmount(() => {
  generation++
  if (timer) clearTimeout(timer)
})
</script>

<template>
  <div class="pc-layout">
    <section class="pc-card pc-input">
      <header>
        <Icon name="leaf_two" :size="17" />
        <h2>{{ pc('title') }}</h2>
        <button class="button small" @click="refresh().catch(fail)">
          <Icon name="arrow_clockwise" :size="13" />{{ pc('refresh') }}
        </button>
      </header>
      <div class="pc-form">
        <label
          >{{ pc('source')
          }}<YSelect
            v-model="source"
            :options="sourceOptions"
            :placeholder="pc('noInput')"
            width="100%"
        /></label>
        <button class="button" :disabled="!observationId || running" @click="importCloud">
          <Icon name="folder_open" :size="14" />{{ pc('import') }}
        </button>
        <div v-if="input" class="pc-source-facts">
          <span
            >{{ pcNumber(input.point_count ?? input.sample_point_count, 0) }}
            <small>{{ pc('pointCount') }}</small></span
          ><span v-if="input.crs" class="mono">{{ input.crs }}</span
          ><span class="pc-badge"
            >{{ input.coordinate_unit || pc('unitUnknown')
            }}<template v-if="input.sample_only"> · {{ pc('sample') }}</template></span
          >
        </div>
        <div class="pc-fields">
          <label
            >{{ pc('unit')
            }}<YSelect
              v-model="unit"
              :options="unitOptions"
              :placeholder="pc('chooseUnit')"
              width="100%" /></label
          ><label
            >{{ pc('association') }}<YSelect v-model="plotId" :options="plotOptions" width="100%"
          /></label>
        </div>
        <label
          >{{ pc('unitSource')
          }}<input v-model="unitSource" class="input" :placeholder="pc('sourceExample')"
        /></label>
        <div class="pc-divider">{{ pc('parameters') }}</div>
        <div class="pc-fields">
          <label
            >{{ pc('voxel')
            }}<YNumber
              v-model="form.voxel"
              :min="0.01"
              :max="10000"
              :step="0.5"
              unit="mm"
              width="100%" /></label
          ><label
            >{{ pc('cluster')
            }}<YNumber
              v-model="form.cluster"
              :min="0.01"
              :max="10000"
              unit="mm"
              width="100%" /></label
          ><label
            >{{ pc('connection')
            }}<YNumber
              v-model="form.connection"
              :min="0.01"
              :max="10000"
              unit="mm"
              width="100%" /></label
          ><label
            >{{ pc('width')
            }}<YNumber v-model="form.width" :min="0.01" :max="10000" unit="mm" width="100%"
          /></label>
        </div>
        <details>
          <summary>{{ pc('advanced') }}</summary>
          <div class="pc-fields pc-advanced">
            <label
              >{{ pc('iterations')
              }}<YNumber v-model="form.iterations" :min="0" :max="100" width="100%" /></label
            ><label
              >{{ pc('neighbors')
              }}<YNumber v-model="form.neighbors" :min="2" :max="32" width="100%" /></label
            ><label
              >{{ pc('topFraction')
              }}<YNumber
                v-model="form.top"
                :min="0.01"
                :max="1"
                :step="0.05"
                :precision="2"
                width="100%" /></label
            ><label
              >{{ pc('target')
              }}<YNumber
                v-model="form.target"
                :min="100"
                :max="50000"
                :step="1000"
                width="100%" /></label
            ><label
              >{{ pc('maxLeaves')
              }}<input
                v-model.number="form.maxLeaves"
                class="input"
                type="number"
                min="1"
                max="200"
                :placeholder="pc('unlimited')"
            /></label>
          </div>
        </details>
        <details>
          <summary>{{ pc('roi') }}</summary>
          <div class="pc-roi">
            <label class="pc-check"
              ><input v-model="roi.enabled" type="checkbox" />{{ pc('roi') }}</label
            ><button v-if="input?.bounds" class="button small" @click="applyFullBounds">
              {{ pc('fullBounds') }}
            </button>
            <div class="pc-fields">
              <label v-for="(axis, index) in ['X', 'Y', 'Z', 'X', 'Y', 'Z']" :key="index"
                >{{ axis }} {{ index < 3 ? pc('minimum') : pc('maximum')
                }}<YNumber
                  v-model="roi.values[index]"
                  :precision="4"
                  :disabled="!roi.enabled"
                  width="100%"
              /></label>
            </div>
          </div>
        </details>
        <div v-if="error" class="pc-error" role="alert">{{ error }}</div>
        <div v-if="job" class="pc-job">
          <span class="pc-badge">{{
            running
              ? pc('running')
              : job.state === 'succeeded'
                ? pc('succeeded')
                : job.state === 'cancelled'
                  ? pc('cancelled')
                  : pc('failed')
          }}</span
          ><span>{{ job.message }}</span
          ><progress v-if="running" :value="job.progress" max="1" />
        </div>
        <footer>
          <button v-if="running" class="button" @click="cancel">{{ pc('cancel') }}</button
          ><button class="button primary" :disabled="!ready" @click="submit">
            <Icon name="play" :size="14" />{{ pc('compute') }}
          </button>
        </footer>
      </div>
    </section>
    <section class="pc-card pc-output">
      <header>
        <h2>{{ pc('leaves') }}</h2>
        <span class="pc-badge">{{ pc('candidate') }}</span
        ><YSelect
          v-if="results.length"
          v-model="selected"
          :options="resultOptions"
          variant="ghost"
        />
      </header>
      <template v-if="activeResult">
        <div class="pc-metrics">
          <div>
            <span>{{ pc('leaves') }}</span
            ><strong>{{ pcNumber(activeResult.leaf_count, 0) }}</strong>
          </div>
          <div>
            <span>{{ pc('length') }}</span
            ><strong>{{ pcNumber(activeResult.average_length_arc_mm) }}<small>mm</small></strong>
          </div>
          <div>
            <span>{{ pc('leafWidth') }}</span
            ><strong>{{ pcNumber(activeResult.average_width_mm) }}<small>mm</small></strong>
          </div>
          <div>
            <span>{{ pc('angle') }}</span
            ><strong
              >{{ pcNumber(activeResult.average_angle_vertical_deg) }}<small>°</small></strong
            >
          </div>
        </div>
        <div class="pc-chart">
          <span>{{ pc('projection') }}</span
          ><svg viewBox="0 0 500 290" role="img" :aria-label="pc('projection')">
            <path d="M35 20V265H475" fill="none" stroke="var(--yz-border)" />
            <path
              d="M35 80H475M35 140H475M35 200H475"
              fill="none"
              stroke="var(--yz-border)"
              stroke-dasharray="3 5"
              opacity="0.5"
            />
            <polyline
              v-for="path in paths"
              :key="path.id"
              :points="path.points"
              fill="none"
              :stroke="path.color"
              :stroke-width="leafId === path.id ? 3.5 : 2"
              :opacity="!leafId || leafId === path.id ? 1 : 0.2"
              @click="leafId = path.id"
            />
          </svg>
        </div>
        <div class="pc-table-wrap">
          <table>
            <thead>
              <tr>
                <th>{{ pc('candidateId') }}</th>
                <th>{{ pc('lengthShort') }} / mm</th>
                <th>{{ pc('widthShort') }} / mm</th>
                <th>{{ pc('angleShort') }} / °</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="leaf in activeResult.leaves"
                :key="leaf.id"
                :class="{ selected: leafId === leaf.id }"
                tabindex="0"
                @click="leafId = leaf.id"
                @keydown.enter="leafId = leaf.id"
              >
                <td>{{ leaf.id }}</td>
                <td>{{ pcNumber(leaf.length_arc_mm) }}</td>
                <td>{{ pcNumber(leaf.width_mm) }}</td>
                <td>{{ pcNumber(leaf.angle_vertical_deg) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="pc-foot-facts">
          <span
            >{{ pc('cloudPoints') }} <b>{{ pcNumber(activeResult.source_point_count, 0) }}</b></span
          ><span
            >{{ pc('processed') }}
            <b>{{ pcNumber(activeResult.processed_point_count, 0) }}</b></span
          ><button class="button small" @click="exportRows">{{ pc('csv') }}</button>
        </div>
        <details class="pc-evidence">
          <summary>
            {{ pc('quality') }}<span class="pc-badge">{{ activeResult.warnings.length }}</span>
          </summary>
          <p v-for="warning in activeResult.warnings" :key="warning">{{ warning }}</p>
          <div v-if="workspacePath" class="pc-files">
            <button
              v-for="file in activeResult.files"
              :key="file"
              class="button small"
              @click="showFile(file)"
            >
              {{ file.split('/').at(-1) }}
            </button>
          </div>
        </details>
      </template>
      <div v-else class="pc-empty">
        <Icon name="leaf_two" :size="35" />
        <h3>{{ pc('empty') }}</h3>
      </div>
    </section>
  </div>
</template>

<style scoped>
.pc-layout {
  display: grid;
  grid-template-columns: minmax(260px, 0.85fr) minmax(320px, 1.4fr);
  gap: 16px;
  align-items: start;
  color: var(--yz-text);
}
.pc-card {
  border: 1px solid var(--yz-border);
  border-radius: 12px;
  background: var(--yz-panel);
  min-width: 0;
  overflow: hidden;
}
.pc-card > header {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--yz-border);
}
h2 {
  font-size: 13px;
  margin: 0;
  font-weight: 650;
}
.pc-card > header > .button,
.pc-card > header > .y-select {
  margin-left: auto;
}
.pc-form {
  display: grid;
  gap: 14px;
  padding: 16px;
}
.pc-form label {
  display: grid;
  gap: 7px;
  font-size: 11px;
  color: var(--yz-muted);
}
.pc-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.pc-divider {
  border-top: 1px solid var(--yz-border);
  padding-top: 15px;
  font-size: 12px;
  font-weight: 600;
}
.pc-form .input {
  width: 100%;
  min-width: 0;
}
.pc-source-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
}
.pc-source-facts small {
  color: var(--yz-muted);
}
.pc-badge {
  display: inline-flex;
  border-radius: 5px;
  padding: 3px 6px;
  background: color-mix(in srgb, #278e75 8%, var(--yz-panel));
  color: #278e75;
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
}
.pc-form summary,
.pc-evidence summary {
  font-size: 11px;
  color: var(--yz-muted);
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 8px;
}
.pc-advanced,
.pc-roi {
  margin-top: 13px;
}
.pc-roi {
  display: grid;
  gap: 12px;
}
.pc-roi .pc-check {
  display: flex;
  align-items: center;
  gap: 6px;
}
.pc-form footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 6px;
}
.pc-error {
  font-size: 12px;
  color: var(--yz-danger, #c45151);
  line-height: 1.5;
}
.pc-job {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  flex-wrap: wrap;
}
.pc-job progress {
  width: 100%;
  height: 4px;
  accent-color: #278e75;
}
.pc-metrics {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 14px;
  padding: 20px 18px;
  border-bottom: 1px solid var(--yz-border);
}
.pc-metrics > div {
  min-width: 0;
}
.pc-metrics span {
  display: block;
  font-size: 10px;
  color: var(--yz-muted);
  margin-bottom: 8px;
}
.pc-metrics strong {
  font-size: 22px;
  font-weight: 550;
  letter-spacing: -0.6px;
}
.pc-metrics small {
  font-size: 10px;
  font-weight: 400;
  margin-left: 3px;
  color: var(--yz-muted);
}
.pc-chart {
  padding: 14px 16px 0;
  background: linear-gradient(
    135deg,
    color-mix(in srgb, #278e75 3%, var(--yz-panel)),
    var(--yz-panel)
  );
}
.pc-chart > span {
  font-size: 10px;
  color: var(--yz-muted);
}
.pc-chart svg {
  display: block;
  width: 100%;
  max-height: 280px;
}
.pc-chart polyline {
  cursor: pointer;
}
.pc-table-wrap {
  overflow: auto;
  max-height: 240px;
}
.pc-table-wrap table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
}
.pc-table-wrap th {
  position: sticky;
  top: 0;
  background: var(--yz-panel);
  color: var(--yz-muted);
  font-weight: 500;
}
.pc-table-wrap th,
.pc-table-wrap td {
  padding: 10px 16px;
  text-align: right;
  border-bottom: 1px solid var(--yz-border);
}
.pc-table-wrap th:first-child,
.pc-table-wrap td:first-child {
  text-align: left;
}
.pc-table-wrap tbody tr {
  cursor: pointer;
}
.pc-table-wrap tr.selected {
  background: color-mix(in srgb, #278e75 8%, var(--yz-panel));
}
.pc-foot-facts {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 16px;
  font-size: 10px;
  color: var(--yz-muted);
  flex-wrap: wrap;
}
.pc-foot-facts b {
  font-weight: 500;
  color: var(--yz-text);
  margin-left: 3px;
}
.pc-foot-facts .button {
  margin-left: auto;
}
.pc-evidence {
  padding: 14px 16px;
  border-top: 1px solid var(--yz-border);
}
.pc-evidence p {
  font-size: 11px;
  line-height: 1.65;
  color: var(--yz-muted);
  margin: 10px 0;
}
.pc-files {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.pc-empty {
  min-height: 340px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: var(--yz-muted);
}
.pc-empty h3 {
  font-size: 12px;
  font-weight: 500;
  margin: 0;
}
</style>
