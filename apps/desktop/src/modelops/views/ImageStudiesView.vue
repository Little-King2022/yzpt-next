<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElDialog } from 'element-plus'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import type { components } from '../../api/schema'
import { api, authorizedFetch, unwrap } from '../../api/client'
import Icon from '../../app/Icon.vue'
import AuthorizedImage from '../../agentic/AuthorizedImage.vue'
import LeafStudyForm from '../LeafStudyForm.vue'
import ResearchScriptForm from '../ResearchScriptForm.vue'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt, mtOr } from '../zh-CN'
import {
  imageStudyTraits,
  preferredStudyImage,
  studyFileLabel,
  studyFileUrl,
  studyImages,
  studyTimeLabel,
  studyKindLabel,
  studySampleLabel,
} from '../imageStudyPresentation'

type Study = components['schemas']['ImageStudyView']
type Source = components['schemas']['ImageSeriesSource']
type Request = components['schemas']['ImageStudyRequest']
type Analysis = components['schemas']['ImageStudyAnalysis']
const store = useModelops(),
  workbench = useWorkbench()
const studies = ref<Study[]>([]),
  selectedId = computed({
    get: () => store.selectedStudyId,
    set: (value) => {
      store.selectedStudyId = value
    },
  }),
  busy = ref(false),
  editing = ref(false)
const selected = computed(() => studies.value.find((s) => s.id === selectedId.value))
const newKind = ref<'series' | 'leaf'>('series')
const inspection = ref<Record<string, unknown> | null>(null)
const previewFile = ref(''),
  expanded = ref(false),
  resultTab = ref('charts'),
  search = ref(''),
  loading = ref(true)
const resultPane = ref<HTMLElement>()
const pictures = computed(() => (selected.value ? studyImages(selected.value) : []))
const previewUrl = computed(() =>
  selected.value && previewFile.value ? studyFileUrl(selected.value.id, previewFile.value) : '',
)
const filteredStudies = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  return studies.value.filter((study) =>
    `${study.name} ${studyTimeLabel(study)} ${studyKindLabel(study)}`
      .toLocaleLowerCase()
      .includes(query),
  )
})
const related = computed(() =>
  studies.value.filter((study) => study.source_study_id === selectedId.value),
)
const sourceStudy = computed(() =>
  studies.value.find((study) => study.id === selected.value?.source_study_id),
)
const subjects = ref(''),
  timeMin = ref(''),
  timeMax = ref('')
const form = reactive<Request>({
  name: '',
  source_dir: '',
  metadata_file: '',
  model_dir: '',
  pixel_size_cm: 0,
  scale_source: '',
  image_column: 'file_name',
  subject_column: 'plant_id',
  group_column: 'ecotype',
  time_column: 'days_after_sowing',
  morphology: 'union_arc',
  device: 'auto',
  threshold: 0.8,
  mask_threshold: 0.5,
  overlap_threshold: 0.8,
})
const analysis = reactive<Analysis>({
  trait: 'projected_leaf_area',
  time_bin: 'observation',
  missing: 'error',
})
const traits = imageStudyTraits
const columns = [
  ['image_column', 'imageColumn'],
  ['subject_column', 'subjectColumn'],
  ['group_column', 'groupColumn'],
  ['time_column', 'timeColumn'],
] as const
const active = computed(() =>
  store.jobs.filter(
    (j) =>
      String(j.params.op ?? '').startsWith('image_study_') &&
      ['queued', 'running'].includes(j.state),
  ),
)
const files = computed(() => selected.value?.files ?? [])
const failed = computed(() =>
  store.jobs
    .filter((j) => String(j.params.op ?? '').startsWith('image_study_') && j.state === 'failed')
    .slice(0, 6),
)
const reproduction = computed(
  () =>
    selected.value?.summary?.reproduction as
      | {
          matched_subject_time_images?: number
          maximum_absolute_difference?: Record<string, number | null>
        }
      | undefined,
)
const warnings = computed(() => selected.value?.summary?.warnings as string[] | undefined)
const columnLabels: Record<string, string> = {
  group: mt('studyColumnGroup'),
  mean: mt('studyColumnMean'),
  std: mt('studyColumnStd'),
  count: mt('studyColumnCount'),
  Source: mt('studyColumnSource'),
}
const qcLabels: Record<string, string> = {
  ok: mt('studyQcOk'),
  empty_segmentation: mt('studyQcEmpty'),
  empty_combined_mask: mt('studyQcEmptyCombined'),
  overlapping_instances: mt('studyQcOverlap'),
  degenerate_hull: mt('studyQcHull'),
}
const tables = computed(() =>
  selected.value?.kind === 'script_analysis'
    ? ((selected.value.summary?.tables ?? []) as {
        title: string
        rows: Record<string, unknown>[]
      }[])
    : [
        { title: mt('studyRanking'), rows: rows('ranking') },
        { title: mt('studyAnova'), rows: rows('anova') },
        { title: mt('studyTukey'), rows: rows('tukey_kramer') },
      ],
)
function rows(key: string): Record<string, unknown>[] {
  const value = selected.value?.summary?.[key]
  return Array.isArray(value)
    ? (value.filter((v) => v && typeof v === 'object') as Record<string, unknown>[])
    : []
}
function display(value: unknown): string {
  if (value == null) return '—'
  if (typeof value === 'number')
    return value !== 0 && Math.abs(value) < 0.001
      ? value.toExponential(3)
      : Number(value.toPrecision(6)).toString()
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}
let refreshVersion = 0
async function refresh() {
  const version = ++refreshVersion
  try {
    const values = unwrap(await api().GET('/api/v1/cv/image-studies'))
    if (version !== refreshVersion) return
    studies.value = values
    if (!selectedId.value && !editing.value) {
      const initial = values.find((study) => study.kind === 'analysis') ?? values[0]
      if (initial) choose(initial)
      else editing.value = true
    }
  } finally {
    if (version === refreshVersion) loading.value = false
  }
}
watch(
  () => store.jobs.map((j) => `${j.id}:${j.state}:${j.publication_state}`).join('|'),
  () => void workbench.perform(refresh),
)
onMounted(() => void workbench.perform(refresh))
watch([() => selected.value?.id, () => store.studyNavigation], () => {
  const study = selected.value
  expanded.value = false
  if (!study) {
    previewFile.value = ''
    return
  }
  editing.value = false
  previewFile.value =
    store.selectedStudyFile && study.files?.includes(store.selectedStudyFile)
      ? store.selectedStudyFile
      : preferredStudyImage(study)
  resultTab.value = previewFile.value ? 'charts' : 'files'
  const request = study.recipe?.request
  if (study.kind === 'extraction' && request && typeof request === 'object') reuse(request, false)
})
watch(
  [selectedId, () => store.studyNavigation],
  () => resultPane.value?.scrollTo({ top: 0, left: 0 }),
  { flush: 'post' },
)
async function perform(action: () => Promise<void>) {
  busy.value = true
  try {
    await workbench.perform(action)
  } finally {
    busy.value = false
  }
}
function source(): Source {
  return {
    source_dir: form.source_dir,
    metadata_file: form.metadata_file,
    image_column: form.image_column,
    subject_column: form.subject_column,
    group_column: form.group_column,
    time_column: form.time_column,
    subjects: subjects.value.split(/[,，\s]+/).filter(Boolean),
    time_min: timeMin.value ? Number(timeMin.value) : null,
    time_max: timeMax.value ? Number(timeMax.value) : null,
  }
}
async function grant(model = false) {
  form.source_dir = await window.yzpt.dialogs.authorizeDirectory(form.source_dir)
  if (model) form.model_dir = await window.yzpt.dialogs.authorizeDirectory(form.model_dir)
}
async function inspect() {
  await perform(async () => {
    await grant()
    inspection.value = unwrap(
      await api().POST('/api/v1/cv/image-studies:inspect', { body: source() }),
    )
  })
}
function headers() {
  return { 'Idempotency-Key': crypto.randomUUID() }
}
async function submit() {
  await perform(async () => {
    await grant(true)
    const job = unwrap(
      await api().POST('/api/v1/cv/image-studies', {
        body: { ...form, ...source() },
        headers: headers(),
      }),
    )
    store.jobs.unshift(job)
  })
}
async function analyze() {
  if (!selected.value) return
  const id = selected.value.id
  await perform(async () => {
    store.jobs.unshift(
      unwrap(
        await api().POST('/api/v1/cv/image-studies/{study_id}:analyze', {
          params: { path: { study_id: id } },
          body: analysis,
          headers: headers(),
        }),
      ),
    )
  })
}
async function reproduce() {
  if (!selected.value) return
  const id = selected.value.id
  await perform(async () => {
    await grant()
    store.jobs.unshift(
      unwrap(
        await api().POST('/api/v1/cv/image-studies/{study_id}:reproduce', {
          params: { path: { study_id: id } },
          body: source(),
          headers: headers(),
        }),
      ),
    )
  })
}
function choose(study: Study) {
  store.selectedStudyFile = ''
  selectedId.value = study.id
  store.studyNavigation++
  editing.value = false
}
function reuse(request: unknown, edit = true) {
  if (!request || typeof request !== 'object') return
  Object.assign(form, request)
  subjects.value = (form.subjects ?? []).join(', ')
  timeMin.value = form.time_min == null ? '' : String(form.time_min)
  timeMax.value = form.time_max == null ? '' : String(form.time_max)
  editing.value = edit
}
function newStudy() {
  selectedId.value = ''
  editing.value = true
}
async function openFile(file: string, download = false) {
  if (!selected.value) return
  if (!download) {
    previewFile.value = file
    store.selectedStudyFile = file
    resultTab.value = 'charts'
    return
  }
  const id = selected.value.id
  await perform(async () => {
    const response = await authorizedFetch(studyFileUrl(id, file))
    if (!response.ok) throw new Error((await response.json()).title)
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download = file.split('/').at(-1) ?? ''
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  })
}
</script>

<template>
  <div class="image-studies" data-testid="image-studies">
    <div class="study-toolbar">
      <strong>{{ mt('studyResults') }}</strong
      ><span class="spacer" />
      <button class="button small" @click="editing = !editing">{{ mt('studyInputs') }}</button>
      <button class="button small" @click="newStudy">
        {{ mt('studyNew') }}
      </button>
    </div>
    <div v-if="editing" class="study-editor">
      <div class="form-actions">
        <button
          class="button small"
          :aria-pressed="newKind === 'series'"
          @click="newKind = 'series'"
        >
          {{ mt('studyNewSeries') }}
        </button>
        <button class="button small" :aria-pressed="newKind === 'leaf'" @click="newKind = 'leaf'">
          {{ mt('studyNewLeaf') }}
        </button>
      </div>
      <LeafStudyForm v-if="editing && newKind === 'leaf'" />
      <form v-if="editing && newKind === 'series'" class="study-form" @submit.prevent="submit">
        <label>{{ mt('studyName') }}<input v-model="form.name" required /></label>
        <label class="wide"
          >{{ mt('imageDirectory') }}<input v-model="form.source_dir" required
        /></label>
        <label class="wide"
          >{{ mt('metadataFile')
          }}<input v-model="form.metadata_file" placeholder="metadata.csv" required
        /></label>
        <label class="wide"
          >{{ mt('modelDirectory') }}<input v-model="form.model_dir" required
        /></label>
        <label v-for="[key, label] in columns" :key="key"
          >{{ mt(label) }}<input v-model="form[key]" required
        /></label>
        <label
          >{{ mt('pixelScale')
          }}<input
            v-model.number="form.pixel_size_cm"
            type="number"
            min="0.000001"
            step="any"
            required
        /></label>
        <label class="wide"
          >{{ mt('scaleSource') }}<input v-model="form.scale_source" required
        /></label>
        <label
          >{{ mt('morphologyMethod')
          }}<select v-model="form.morphology">
            <option value="union_arc">{{ mt('unionArc') }}</option>
            <option value="xor_boundary_pixels">{{ mt('xorPixels') }}</option>
          </select></label
        >
        <label
          >{{ mt('studyConfidence')
          }}<input
            v-model.number="form.threshold"
            type="number"
            min="0.001"
            max="0.999"
            step="0.01"
        /></label>
        <label
          >{{ mt('studyMask')
          }}<input
            v-model.number="form.mask_threshold"
            type="number"
            min="0.001"
            max="0.999"
            step="0.01"
        /></label>
        <label
          >{{ mt('studyOverlap')
          }}<input
            v-model.number="form.overlap_threshold"
            type="number"
            min="0.001"
            max="1"
            step="0.01"
        /></label>
        <label>{{ mt('subjectFilter') }}<input v-model="subjects" placeholder="1, 2, 3" /></label>
        <label>{{ mt('firstTime') }}<input v-model="timeMin" type="number" step="any" /></label>
        <label>{{ mt('lastTime') }}<input v-model="timeMax" type="number" step="any" /></label>
        <div class="form-actions wide">
          <button type="button" class="button" :disabled="busy" @click="inspect">
            {{ mt('studyInspect') }}</button
          ><button type="submit" class="button primary" :disabled="busy">
            {{ mt('studyExtract') }}
          </button>
        </div>
        <div v-if="inspection" class="metrics wide">
          <span
            >{{ mt('studyImages') }} <b>{{ inspection.image_count }}</b></span
          ><span
            >{{ mt('studySubjects') }} <b>{{ inspection.subject_count }}</b></span
          >
        </div>
      </form>
    </div>
    <div v-if="active.length || failed.length" class="study-jobs">
      <div v-for="job in active" :key="job.id" class="job-row">
        <span>{{ job.title }}</span
        ><progress :value="job.progress" max="1" /><span>{{ job.message }}</span
        ><button class="button small" @click="workbench.perform(() => store.cancelJob(job.id))">
          {{ mt('cancel') }}
        </button>
      </div>
      <details v-if="failed.length" class="failed-jobs">
        <summary>{{ mt('studyFailed') }} · {{ failed.length }}</summary>
        <div v-for="job in failed" :key="job.id" class="failed-job">
          <strong>{{ job.title }}</strong
          ><span>{{ job.message }}</span>
          <button
            v-if="job.params.op === 'image_study_extract'"
            class="button small"
            @click="reuse(job.params.request)"
          >
            {{ mt('studyReuseParameters') }}
          </button>
        </div>
      </details>
    </div>
    <div v-if="loading && !editing" class="empty" role="status">{{ mt('studyLoading') }}</div>
    <div v-else-if="!studies.length && !editing" class="empty">
      <Icon name="image_multiple" :size="30" /><strong>{{ mt('studyNoResults') }}</strong>
    </div>
    <div v-if="studies.length" v-show="!editing" class="study-browser">
      <aside class="study-index">
        <input
          v-model="search"
          type="search"
          :aria-label="mt('studySearch')"
          :placeholder="mt('studySearch')"
        />
        <div class="study-list" :aria-label="mt('studyResults')">
          <button
            v-for="study in filteredStudies"
            :key="study.id"
            class="study-card"
            :data-study-id="study.id"
            :class="{ active: selectedId === study.id }"
            :aria-pressed="selectedId === study.id"
            @click="choose(study)"
          >
            <span class="status-tag">{{ studyKindLabel(study) }}</span
            ><strong>{{ study.name }}</strong
            ><span class="study-subtitle">{{ studyTimeLabel(study) }}</span
            ><span>{{ studySampleLabel(study) }}</span
            ><time>{{ new Date(study.created_at).toLocaleString() }}</time>
          </button>
          <span v-if="!filteredStudies.length" class="empty">{{ mt('studyNoMatch') }}</span>
        </div>
      </aside>
      <div v-if="selectedId && !selected" class="empty" role="alert">
        <Icon name="warning" :size="24" /><strong>{{ mt('studyUnavailable') }}</strong>
      </div>
      <section v-else-if="selected" ref="resultPane" class="study-result">
        <header class="result-heading">
          <div>
            <h2>{{ selected.name }}</h2>
            <span class="result-meta"
              >{{ studyTimeLabel(selected) }} · {{ studySampleLabel(selected) }}</span
            >
          </div>
          <span class="status-tag">{{ studyKindLabel(selected) }}</span>
        </header>
        <div v-if="related.length || sourceStudy" class="related-studies">
          <template v-if="related.length"
            ><strong>{{ mt('studyRelated') }}</strong>
            <button
              v-for="study in related"
              :key="study.id"
              class="button small"
              @click="choose(study)"
            >
              <Icon name="data_usage" :size="14" />{{
                study.kind === 'script_analysis' ? study.name : studyTimeLabel(study)
              }}
            </button>
          </template>
          <button v-if="sourceStudy" class="source-link" @click="choose(sourceStudy)">
            <Icon name="arrow_left" :size="14" />{{ mt('studySourceResult') }}
          </button>
        </div>
        <div v-if="selected.kind === 'extraction'" class="analysis-controls">
          <label
            >{{ mt('studyTrait')
            }}<select v-model="analysis.trait">
              <option v-for="trait in traits" :key="trait" :value="trait">{{ mt(trait) }}</option>
            </select></label
          >
          <label
            >{{ mt('studyTimeBin')
            }}<select v-model="analysis.time_bin">
              <option value="observation">{{ mt('studyObservation') }}</option>
              <option value="day">{{ mt('studyDay') }}</option>
            </select></label
          >
          <label
            >{{ mt('studyMissing')
            }}<select v-model="analysis.missing">
              <option value="error">{{ mt('studyMissingError') }}</option>
              <option value="complete_subjects">{{ mt('studyComplete') }}</option>
            </select></label
          >
          <button class="button primary" :disabled="busy" @click="analyze">
            {{ mt('studyAnalyze') }}
          </button>
          <button class="button" :disabled="busy" @click="editing ? reproduce() : (editing = true)">
            {{ mt('studyReproduce') }}
          </button>
        </div>
        <ResearchScriptForm :study="selected" />
        <TabsRoot v-model="resultTab" class="result-tabs">
          <TabsList class="result-tab-list" :aria-label="mt('studyDetails')">
            <TabsTrigger value="charts"
              >{{ mt('studyCharts') }}<span>{{ pictures.length }}</span></TabsTrigger
            >
            <TabsTrigger
              v-if="selected.kind === 'analysis' || selected.kind === 'script_analysis'"
              value="statistics"
              >{{ mt('studyStatistics') }}</TabsTrigger
            >
            <TabsTrigger value="files"
              >{{ mt('studyFiles') }}<span>{{ files.length }}</span></TabsTrigger
            >
            <TabsTrigger value="quality">{{ mt('studyQc') }}</TabsTrigger>
          </TabsList>
          <TabsContent value="charts" class="result-tab-body">
            <template v-if="previewFile">
              <div class="chart-toolbar">
                <h3>{{ studyFileLabel(previewFile) }}</h3>
                <span class="spacer" />
                <button class="button small" @click="expanded = true">
                  <Icon name="arrow_maximize" :size="14" />{{ mt('studyExpandChart') }}
                </button>
                <button class="button small" :disabled="busy" @click="openFile(previewFile, true)">
                  <Icon name="arrow_download" :size="14" />{{ mt('studySaveChart') }}
                </button>
              </div>
              <button
                class="chart-hero"
                :aria-label="`${mt('studyExpandChart')} · ${studyFileLabel(previewFile)}`"
                @click="expanded = true"
              >
                <AuthorizedImage
                  :src="previewUrl"
                  :alt="studyFileLabel(previewFile)"
                  scope="modelops"
                />
              </button>
            </template>
            <div v-else class="empty">
              <Icon name="image_multiple" :size="30" /><strong>{{ mt('studyNoCharts') }}</strong>
            </div>
            <div class="chart-gallery" :aria-label="mt('studyCharts')">
              <button
                v-for="file in pictures"
                :key="file"
                class="chart-tile"
                :class="{ active: previewFile === file }"
                :aria-pressed="previewFile === file"
                @click="openFile(file)"
              >
                <AuthorizedImage
                  :src="studyFileUrl(selected.id, file)"
                  :alt="studyFileLabel(file)"
                  scope="modelops"
                />
                <span>{{ studyFileLabel(file) }}</span>
              </button>
            </div>
          </TabsContent>
          <TabsContent value="quality" class="result-tab-body">
            <div v-if="selected.summary?.qc" class="metrics">
              <strong>{{ mt('studyQc') }}</strong
              ><span
                v-for="(value, key) in selected.summary.qc as Record<string, unknown>"
                :key="key"
                >{{ qcLabels[key] ?? key }} <b>{{ value }}</b></span
              >
            </div>
            <div v-if="selected.kind === 'extraction' && selected.recipe?.request" class="metrics">
              <span
                >{{ mt('studyScale') }}
                <b>{{ (selected.recipe.request as Request).pixel_size_cm }} cm/px</b></span
              >
              <span>{{ (selected.recipe.request as Request).scale_source }}</span>
            </div>
            <div v-if="reproduction" class="table-wrap">
              <h3>
                {{ mt('studyReproduction') }} · {{ mt('studySharedImages') }}
                {{ reproduction.matched_subject_time_images }}
              </h3>
              <table>
                <thead>
                  <tr>
                    <th>{{ mt('studyTrait') }}</th>
                    <th>{{ mt('studyMaxDifference') }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(value, trait) in reproduction.maximum_absolute_difference"
                    :key="trait"
                  >
                    <td>{{ mtOr(trait) }}</td>
                    <td>{{ display(value) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <details v-if="warnings?.length">
              <summary>{{ mt('studyWarnings') }}</summary>
              <ul>
                <li v-for="warning in warnings" :key="warning">{{ warning }}</li>
              </ul>
            </details>
          </TabsContent>
          <TabsContent value="statistics" class="result-tab-body">
            <template v-for="table in tables" :key="table.title"
              ><div v-if="table.rows.length" class="table-wrap">
                <h3>{{ table.title }}</h3>
                <table>
                  <thead>
                    <tr>
                      <th v-for="key in Object.keys(table.rows[0])" :key="key">
                        {{ columnLabels[key] ?? key }}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(row, index) in table.rows" :key="index">
                      <td v-for="(value, key) in row" :key="key">{{ display(value) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div></template
            >
          </TabsContent>
          <TabsContent value="files" class="result-tab-body">
            <div class="file-list">
              <div v-for="file in files" :key="file" class="file-row">
                <div class="file-identity">
                  <button v-if="pictures.includes(file)" class="file-name" @click="openFile(file)">
                    {{ studyFileLabel(file) }}</button
                  ><strong v-else>{{ studyFileLabel(file) }}</strong
                  ><span>{{ file.split('/').at(-1) }}</span>
                </div>
                <button class="button small" @click="openFile(file, true)">
                  {{ mt('studyDownload') }}
                </button>
              </div>
            </div>
          </TabsContent>
        </TabsRoot>
      </section>
    </div>
    <ElDialog
      v-model="expanded"
      :title="studyFileLabel(previewFile)"
      width="90%"
      append-to-body
      destroy-on-close
    >
      <div class="expanded-chart">
        <AuthorizedImage
          v-if="expanded && previewUrl"
          :src="previewUrl"
          :alt="studyFileLabel(previewFile)"
          scope="modelops"
        />
      </div>
      <template #footer
        ><button class="button" :disabled="busy" @click="openFile(previewFile, true)">
          {{ mt('studySaveChart') }}
        </button></template
      >
    </ElDialog>
  </div>
</template>

<style scoped>
.image-studies {
  height: 100%;
  min-height: 0;
  min-width: 0;
  box-sizing: border-box;
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 18px;
  overflow: hidden;
  color: var(--yz-text);
  container-type: inline-size;
}
.study-toolbar {
  flex: none;
}
.study-editor {
  flex: 1;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}
.study-editor > .form-actions {
  margin-bottom: 14px;
}
.study-jobs {
  display: grid;
  gap: 10px;
  flex: 0 1 auto;
  min-height: 0;
  max-height: 25%;
  overflow: auto;
  overscroll-behavior: contain;
}
.study-browser {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 210px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  gap: 22px;
  overflow: hidden;
}
.study-index {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  gap: 12px;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}
.result-heading {
  display: flex;
  align-items: start;
  justify-content: space-between;
  gap: 14px;
}
.result-heading h2 {
  margin: 0 0 5px;
  font-size: 19px;
  overflow-wrap: anywhere;
}
.result-meta {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.related-studies {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: var(--yz-fs-xs);
}
.source-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0;
  border: 0;
  background: none;
  color: var(--yz-accent);
  cursor: pointer;
}
.result-tabs {
  min-width: 0;
}
.result-tab-list {
  display: flex;
  gap: 18px;
  overflow: auto;
  border-bottom: 1px solid var(--yz-border);
}
.result-tab-list button {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
  padding: 10px 0;
  border: 0;
  border-bottom: 2px solid transparent;
  background: none;
  color: var(--yz-muted);
  cursor: pointer;
}
.result-tab-list button[data-state='active'] {
  color: var(--yz-accent);
  border-bottom-color: var(--yz-accent);
  font-weight: 600;
}
.result-tab-list button span {
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--yz-subtle);
  font-size: var(--yz-fs-xs);
}
.result-tab-body {
  display: grid;
  gap: 14px;
  padding-top: 16px;
}
.chart-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.chart-toolbar h3 {
  margin: 0;
}
.chart-hero {
  padding: 0;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  overflow: hidden;
  background: white;
  cursor: zoom-in;
}
.chart-hero :deep(img) {
  width: 100%;
  max-height: 480px;
  object-fit: contain;
  display: block;
}
.chart-gallery {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(125px, 1fr));
  gap: 10px;
}
.chart-tile {
  display: grid;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
  padding: 5px;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  background: var(--yz-panel);
  color: var(--yz-muted);
  text-align: left;
  cursor: pointer;
}
.chart-tile.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
  box-shadow: inset 0 0 0 1px var(--yz-accent);
}
.chart-tile :deep(img) {
  width: 100%;
  height: 88px;
  object-fit: contain;
  background: white;
  border-radius: 4px;
}
.chart-tile span {
  padding: 2px 4px;
  font-size: var(--yz-fs-xs);
  overflow-wrap: anywhere;
}
.expanded-chart :deep(img) {
  display: block;
  width: 100%;
  max-height: 72vh;
  object-fit: contain;
  background: white;
}
.file-identity {
  display: grid;
  gap: 4px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.file-identity strong {
  font-weight: 500;
}
.file-identity span {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
@container (max-width: 650px) {
  .study-browser {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: minmax(0, 200px) minmax(0, 1fr);
  }
}
.study-toolbar,
.form-actions,
.metrics,
.job-row,
.file-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
.spacer {
  flex: 1;
}
.study-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  padding: 16px;
}
label {
  display: grid;
  gap: 5px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-sm);
}
input,
select {
  min-width: 0;
  width: 100%;
  padding: 7px 9px;
  border: 1px solid var(--yz-border);
  border-radius: 5px;
  background: var(--yz-panel);
  color: var(--yz-text);
}
.wide {
  grid-column: 1 / -1;
}
.study-list {
  display: grid;
  align-content: start;
  gap: 10px;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  padding: 2px 4px 2px 2px;
}
.study-card {
  display: grid;
  justify-items: start;
  gap: 6px;
  text-align: left;
  padding: 14px;
  border: 1px solid var(--yz-border);
  border-radius: 9px;
  background: var(--yz-panel);
  color: var(--yz-text);
  cursor: pointer;
  min-width: 0;
  overflow-wrap: anywhere;
}
.study-card.active {
  border-color: var(--yz-accent);
  background: var(--yz-selected);
}
.study-card time,
.study-card > span:last-of-type {
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.study-result {
  display: grid;
  align-content: start;
  gap: 14px;
  min-width: 0;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  padding-right: 6px;
}
.analysis-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: end;
}
.table-wrap {
  overflow: auto;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--yz-fs-sm);
  font-variant-numeric: tabular-nums;
}
th,
td {
  text-align: left;
  white-space: nowrap;
  padding: 8px 12px;
  border-bottom: 1px solid var(--yz-border);
}
th {
  color: var(--yz-muted);
  font-weight: 500;
}
h3 {
  margin: 0 0 8px;
  font-size: var(--yz-fs-sm);
}
.file-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 8px;
}
.file-row {
  justify-content: space-between;
  min-width: 0;
  border-bottom: 1px solid var(--yz-border);
  padding-bottom: 6px;
  font-size: var(--yz-fs-sm);
}
.file-name {
  border: 0;
  background: none;
  color: var(--yz-accent);
  cursor: pointer;
  text-align: left;
  overflow-wrap: anywhere;
}
.empty {
  display: grid;
  gap: 12px;
  justify-items: center;
  padding: 32px;
  color: var(--yz-muted);
}
.job-row {
  padding: 10px;
  background: var(--yz-selected);
  border-radius: 6px;
  font-size: var(--yz-fs-sm);
}
.job-row progress {
  min-width: 60px;
}
.failed-job {
  display: grid;
  gap: 8px;
  padding: 12px 0;
  border-bottom: 1px solid var(--yz-border);
  font-size: var(--yz-fs-sm);
  overflow-wrap: anywhere;
}
.failed-job .button {
  justify-self: start;
}
.metrics {
  flex-wrap: wrap;
}
</style>
