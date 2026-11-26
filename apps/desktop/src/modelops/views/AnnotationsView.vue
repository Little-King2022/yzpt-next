<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { confirmAction } from '../../app/confirm'
import type { components } from '../../api/schema'
import { useModelops } from '../../stores/modelops'
import AnnotationCanvas from '../annotations/AnnotationCanvas.vue'
import AnnotationSpecDialog from '../annotations/AnnotationSpecDialog.vue'
import {
  annotationApi,
  type AnnotationDiff,
  type AnnotationEdit,
  type AnnotationImage,
  type AnnotationIssue,
  type AnnotationQueue,
  type AnnotationSample,
  type AnnotationSpec,
  type GeometryEdit,
} from '../annotations/api'
import { classColor, draftObjectIssue, reviewClasses } from '../annotations/geometry'
import { mt, mtOr } from '../zh-CN'

type Schemas = components['schemas']
type Mode = 'select' | 'box' | 'polygon'
const store = useModelops()
const task = computed(() => store.selectedTask)
const datasets = computed(() =>
  store.detail?.task.id === task.value?.id ? (store.detail?.datasets ?? []) : [],
)
const datasetId = ref('')
const spec = ref<AnnotationSpec | null>(null)
const specOpen = ref(false)
const scoreThreshold = ref(0.5)
const maskThreshold = ref(0.5)
const samples = ref<AnnotationSample[]>([])
const sampleCount = ref(24)
const groupKey = ref('group')
const seed = ref(0)
const allOffset = ref(0)
const allImages = ref(false)
const history = ref<Schemas['AnnotationHistory']>()
const revision = ref(0)
const difference = ref<AnnotationDiff>()
const queue = ref<AnnotationQueue>()
const queueOffset = ref(0)
const activeIssue = ref<AnnotationIssue>()
const image = ref<AnnotationImage>()
const imageId = ref('')
const selected = ref('')
const mode = ref<Mode>('select')
const classId = ref(0)
const reviewedEmpty = ref(false)
const acknowledge = ref(false)
const edits = ref<Record<string, AnnotationEdit>>({})
const draftClasses = ref<string[]>()
const error = ref('')
const busy = ref(false)
const loading = ref(false)
const visited = ref(store.view === 'annotations')
let nextDraft = 0
let loadSequence = 0
const dirty = computed(
  () =>
    Object.keys(edits.value).length > 0 ||
    reviewedEmpty.value !== (image.value?.reviewed_empty ?? false) ||
    acknowledge.value,
)
const isHead = computed(() => revision.value === history.value?.current_revision)
const editable = computed(() => isHead.value && !loading.value && !busy.value)
const taskType = computed(() => task.value?.task_type)
const geometry = computed(() =>
  taskType.value === 'object_detection'
    ? 'box'
    : taskType.value === 'image_classification'
      ? 'class'
      : 'polygon',
)
const specClasses = computed(() => spec.value?.classes.map((row) => row.name))
const classState = computed(() =>
  reviewClasses(image.value?.classes ?? [], specClasses.value, isHead.value),
)
const classes = computed(() => draftClasses.value ?? classState.value.names)
const classMismatch = computed(
  () =>
    classState.value.mismatch ||
    (draftClasses.value !== undefined &&
      (draftClasses.value.length !== classState.value.names.length ||
        draftClasses.value.some((label, index) => label !== classState.value.names[index]))),
)
const canAnnotate = computed(
  () => editable.value && classes.value.length > 0 && !classMismatch.value,
)
watch(
  dirty,
  (value) => {
    draftClasses.value = value ? [...classState.value.names] : undefined
  },
  { flush: 'sync' },
)
watch(classes, (names) => {
  if (classId.value >= names.length) classId.value = 0
})
const visibleObjects = computed(() => {
  const list = (image.value?.objects ?? []).map((obj) => {
    const draft = edits.value[obj.id]
    if (!draft) return obj
    const { id: _id, ...changes } = draft
    const polygon = changes.bbox ? null : (changes.polygon ?? obj.polygon)
    return {
      ...obj,
      ...changes,
      polygon,
      class_id: changes.class_id ?? obj.class_id,
      has_mask: changes.bbox || changes.polygon ? false : obj.has_mask,
      mask_url: changes.bbox || changes.polygon ? null : obj.mask_url,
    }
  })
  for (const [id, draft] of Object.entries(edits.value)) {
    if (!draft.id) {
      list.push({ ...draft, id, class_id: draft.class_id ?? -1, source: 'human', has_mask: false })
    }
  }
  return list
})
const currentObject = computed(() => visibleObjects.value.find((obj) => obj.id === selected.value))
const invalidObjects = computed(() => {
  const issues = new Map<string, Parameters<typeof mt>[0]>()
  if (!image.value) return issues
  const { width, height } = image.value.image
  const multipleLabels =
    geometry.value === 'class' &&
    visibleObjects.value.filter((row) => row.review !== 'rejected').length > 1
  for (const object of visibleObjects.value) {
    if (edits.value[object.id]?.review !== 'corrected') continue
    const issue = draftObjectIssue(object, classes.value.length, geometry.value, width, height)
    if (issue) issues.set(object.id, issue)
    else if (multipleLabels) issues.set(object.id, 'annotationSingleClass')
  }
  return issues
})
const selectedIssue = computed(() => invalidObjects.value.get(selected.value))
const canSave = computed(() => canAnnotate.value && dirty.value && !invalidObjects.value.size)
const jobs = computed(() =>
  store.jobs
    .filter(
      (job) =>
        job.params?.dataset_id === datasetId.value &&
        ['annotation_check', 'annotation_sam3'].includes(String(job.params?.op)),
    )
    .sort((left, right) => right.created_at.localeCompare(left.created_at)),
)
const activeJob = computed(() =>
  jobs.value.find((job) => ['queued', 'running'].includes(job.state)),
)
const samReady = computed(
  () =>
    canAnnotate.value &&
    !!spec.value &&
    !dirty.value &&
    !activeJob.value &&
    geometry.value !== 'class' &&
    Number.isFinite(scoreThreshold.value) &&
    Number.isFinite(maskThreshold.value) &&
    scoreThreshold.value > 0 &&
    scoreThreshold.value <= 1 &&
    maskThreshold.value > 0 &&
    maskThreshold.value < 1,
)
const lastJob = computed(() => jobs.value[0])
const currentRecord = computed(() =>
  history.value?.revisions.find((row) => row.revision === revision.value),
)
const hasCandidate = computed(() =>
  store.detail?.candidates.some((row) => row.data.task_type === taskType.value),
)
const classLabel = (index: number | null | undefined) =>
  index == null ? '' : (classes.value[index] ?? '')
function describeError(cause: unknown) {
  return cause instanceof Error ? cause.message : mt('annotationError')
}
async function perform(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await action()
  } catch (cause) {
    error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}
async function loadSpec() {
  const id = task.value?.id
  if (!id) return
  try {
    const value = await annotationApi.spec(id)
    if (task.value?.id === id) spec.value = value
  } catch (cause) {
    error.value = describeError(cause)
  }
}
function onSpecSaved() {
  void loadSpec()
  void store.refreshDetail().catch((cause: unknown) => {
    error.value = describeError(cause)
  })
}
async function readSamples(id: string) {
  if (!allImages.value)
    return (await annotationApi.sample(id, sampleCount.value, groupKey.value, seed.value)).samples
  return (await store.loadDatasetSamples(id, allOffset.value, 24)).samples
}
async function refresh(
  options: { head?: boolean; reset?: boolean; issue?: AnnotationIssue; nextImage?: string } = {},
) {
  const id = datasetId.value
  if (!id) return
  const sequence = ++loadSequence
  loading.value = true
  error.value = ''
  try {
    const chain = await annotationApi.history(id)
    const target = options.head || !revision.value ? chain.current_revision : revision.value
    const [items, findings, changes] = await Promise.all([
      readSamples(id),
      annotationApi.queue(id, target, queueOffset.value),
      annotationApi.diff(id, target),
    ])
    if (loadSequence !== sequence) return
    const next =
      options.issue?.image_id ??
      options.nextImage ??
      (options.reset ? items[0]?.id : imageId.value || items[0]?.id)
    const frame = next ? await annotationApi.image(id, next, target) : undefined
    if (loadSequence !== sequence) return
    history.value = chain
    revision.value = target
    difference.value = changes
    queue.value = findings
    samples.value = items
    image.value = frame
    imageId.value = next ?? ''
    activeIssue.value = options.issue
    reviewedEmpty.value = frame?.reviewed_empty ?? false
    acknowledge.value = false
    selected.value = options.issue?.object_ids?.[0] ?? ''
    edits.value = {}
    mode.value = 'select'
  } catch (cause) {
    if (loadSequence === sequence) error.value = describeError(cause)
  } finally {
    if (loadSequence === sequence) loading.value = false
  }
}
watch(
  [
    () => task.value?.id,
    () => task.value?.stages.find((stage) => stage.stage === 'annotation_spec')?.updated_at,
  ],
  ([id], previous) => {
    if (id !== previous?.[0]) spec.value = null
    if (visited.value) void loadSpec()
  },
  { immediate: true },
)
watch(
  datasets,
  (items) => {
    if (!items.some((item) => item.id === datasetId.value)) datasetId.value = items.at(-1)?.id ?? ''
  },
  { immediate: true },
)
watch(datasetId, () => {
  image.value = undefined
  imageId.value = ''
  history.value = undefined
  queue.value = undefined
  queueOffset.value = allOffset.value = 0
  revision.value = 0
  if (visited.value && datasetId.value) void refresh({ reset: true })
})
watch(
  () => store.view,
  (view) => {
    if (view !== 'annotations' || visited.value) return
    visited.value = true
    void loadSpec()
    if (datasetId.value) void refresh({ reset: true })
  },
)
watch(
  () => lastJob.value?.state,
  (state, previous) => {
    if (state === 'succeeded' && previous && previous !== 'succeeded' && !dirty.value)
      void refresh({ head: isHead.value })
  },
)
function selectObject(id: string) {
  selected.value = id
  const row = visibleObjects.value.find((obj) => obj.id === id)
  if (row && classLabel(row.class_id)) classId.value = row.class_id
}
function changeMode(next: Mode) {
  if (!canAnnotate.value) return
  mode.value = next
}
function draw(value: GeometryEdit) {
  if (!canAnnotate.value) return
  const id = `new-${++nextDraft}`
  edits.value = { ...edits.value, [id]: { ...value, review: 'corrected', class_id: classId.value } }
  reviewedEmpty.value = false
  selected.value = id
  mode.value = 'select'
}
function modify(id: string, value: GeometryEdit) {
  if (!canAnnotate.value) return
  const existing = edits.value[id] ?? { id }
  edits.value = { ...edits.value, [id]: { ...existing, ...value, review: 'corrected' } }
}
function applyClass() {
  if (!canAnnotate.value) return
  if (!currentObject.value && geometry.value === 'class') {
    draw({})
    return
  }
  if (!currentObject.value) return
  const id = currentObject.value.id
  edits.value = {
    ...edits.value,
    [id]: { ...(edits.value[id] ?? { id }), class_id: classId.value, review: 'corrected' },
  }
}
function review(next: 'accepted' | 'rejected') {
  if (!currentObject.value || !canAnnotate.value) return
  const id = currentObject.value.id
  if (next === 'accepted' && edits.value[id]?.review === 'corrected') return
  if (id.startsWith('new-')) {
    const copy = { ...edits.value }
    delete copy[id]
    edits.value = copy
    selected.value = ''
    return
  }
  edits.value = { ...edits.value, [id]: { id, review: next } }
}
function clearDraft() {
  reviewedEmpty.value = image.value?.reviewed_empty ?? false
  acknowledge.value = false
  edits.value = {}
  mode.value = 'select'
}
function save() {
  if (!canSave.value || !image.value) return
  void perform(async () => {
    await annotationApi.save(datasetId.value, {
      base_revision: revision.value,
      image_id: imageId.value,
      expected_classes: image.value?.classes.length === 0 ? classes.value : undefined,
      edits: Object.values(edits.value),
      reviewed_empty: reviewedEmpty.value,
      acknowledge_predictions: acknowledge.value,
    })
    clearDraft()
    await refresh({ head: true, nextImage: imageId.value })
    void store.refreshDetail().catch(() => {})
    ElMessage.success(mt('annotationSaved'))
  })
}
function chooseRevision(event: Event) {
  revision.value = Number((event.target as HTMLSelectElement).value)
  queueOffset.value = 0
  void refresh()
}
function jump(issue: AnnotationIssue) {
  if (!dirty.value) void refresh({ issue })
}
function step(delta: number) {
  if (dirty.value || loading.value) return
  const index = samples.value.findIndex((row) => row.id === imageId.value)
  const next = samples.value[index + delta]
  if (next) void refresh({ nextImage: next.id })
}
function changeSamplePage(delta: number) {
  if (dirty.value || loading.value) return
  allOffset.value = Math.max(0, allOffset.value + delta)
  void refresh({ reset: true, head: isHead.value })
}
function pageQueue(delta: number) {
  queueOffset.value = Math.max(0, queueOffset.value + delta)
  void refresh({ nextImage: imageId.value })
}
function check() {
  void perform(async () => {
    await annotationApi.check(datasetId.value, revision.value)
    await store.refreshJobs()
  })
}
async function sam(kind: 'prelabel' | 'refine', one: boolean, useExample = false) {
  if (!samReady.value) return
  if (kind === 'prelabel' && spec.value?.classes.some((item) => !item.prompt)) {
    specOpen.value = true
    return
  }
  const example = currentObject.value
  const bounds = example?.bbox
  try {
    await confirmAction(mt('annotationSamApproval'), '', { confirmButtonText: mt('annotationRun') })
  } catch {
    return
  }
  void perform(async () => {
    await annotationApi.sam(datasetId.value, {
      base_revision: revision.value,
      mode: kind,
      approved: true,
      confidence: scoreThreshold.value,
      mask_threshold: maskThreshold.value,
      image_ids: one ? [imageId.value] : samples.value.slice(0, 100).map((item) => item.id),
      exemplars:
        useExample && example && bounds?.length === 4
          ? [
              {
                image_id: imageId.value,
                class_id: example.class_id,
                bbox: [bounds[0]!, bounds[1]!, bounds[2]!, bounds[3]!],
                positive: true,
              },
            ]
          : undefined,
    })
    await store.refreshJobs()
  })
}
function accept() {
  void perform(async () => {
    history.value = await annotationApi.accept(datasetId.value, revision.value)
    ElMessage.success(mt('annotationAcceptedRevision'))
  })
}
function freeze() {
  void perform(async () => {
    await store.createSnapshot(datasetId.value, revision.value)
    ElMessage.success(mt('snapshotCreated'))
  })
}
function keyboard(event: KeyboardEvent) {
  if (event.defaultPrevented || event.altKey) return
  const target = event.target as HTMLElement | null
  if (target?.closest('input, select, textarea, [contenteditable]')) return
  if (event.ctrlKey || event.metaKey) {
    if (event.key.toLowerCase() === 's') {
      event.preventDefault()
      save()
    }
    return
  }
  const key = event.key.toLowerCase()
  if (key === 'b' && geometry.value === 'box') changeMode('box')
  else if (key === 'p' && geometry.value === 'polygon') changeMode('polygon')
  else if (key === 'escape') changeMode('select')
  else if (key === 'a') review('accepted')
  else if (key === 'x') review('rejected')
  else if (key === '[') step(-1)
  else if (key === ']') step(1)
  else return
  event.preventDefault()
}
</script>

<template>
  <div class="cv-view annotation-view" @keydown="keyboard">
    <header class="annotation-head">
      <div>
        <strong>{{ mt('annotation_spec') }}</strong>
        <div v-if="spec" class="spec-summary">
          <span class="status-tag">{{ mt(spec.geometry) }}</span>
          <span v-if="spec.tile_size">{{ spec.tile_size }} px</span>
          <span v-if="spec.gsd">{{ spec.gsd }} m/px</span>
          <span v-for="row in spec.classes" :key="row.name" class="status-tag"
            >{{ row.name }} · {{ row.target_count }}</span
          >
        </div>
      </div>
      <button class="button small" type="button" @click="specOpen = true">
        {{ mt(spec ? 'annotationEditSpec' : 'annotationCreateSpec') }}
      </button>
    </header>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div v-if="!datasets.length" class="empty">
      <Icon name="image_multiple" :size="26" />
      <span>{{ mt('noDatasets') }}</span>
      <button class="button primary small" type="button" @click="store.view = 'datasets'">
        {{ mt('datasets') }}
      </button>
    </div>
    <template v-else>
      <div class="annotation-fields">
        <label
          >{{ mt('datasets') }}
          <select v-model="datasetId" :disabled="dirty || busy">
            <option v-for="item in datasets" :key="item.id" :value="item.id">
              {{ item.name }}
            </option>
          </select>
        </label>
        <label
          >{{ mt('annotationRevision') }}
          <select :value="revision" :disabled="dirty || busy || loading" @change="chooseRevision">
            <option
              v-for="item in [...(history?.revisions ?? [])].reverse()"
              :key="item.revision"
              :value="item.revision"
            >
              r{{ item.revision }} · {{ mtOr(item.operation ?? 'import') }} ·
              {{ mtOr(item.source) }}
            </option>
          </select>
        </label>
        <button
          class="agent-icon-button"
          type="button"
          :title="mt('annotationLatest')"
          :aria-label="mt('annotationLatest')"
          :disabled="dirty || busy || loading"
          @click="refresh({ head: true })"
        >
          <Icon name="arrow_sync" :size="16" />
        </button>
      </div>
      <div v-if="currentRecord" class="revision-line">
        <span class="status-tag">r{{ revision }}</span>
        <span v-if="currentRecord.parent_revision" class="mono"
          >← r{{ currentRecord.parent_revision }}</span
        >
        <span class="mono" :title="currentRecord.sha256">{{
          currentRecord.sha256.slice(0, 10)
        }}</span>
        <span v-if="history?.accepted_revision === revision" class="status-tag passed">{{
          mt('annotationAcceptedRevision')
        }}</span>
        <span v-if="difference"
          >{{ mt('annotationDiff') }} +{{ difference.added }} · ~{{ difference.changed }} · −{{
            difference.rejected
          }}</span
        >
        <button
          class="button small"
          type="button"
          :disabled="dirty || busy || loading"
          @click="accept"
        >
          {{ mt('annotationAcceptRevision') }}
        </button>
        <button
          class="button small"
          type="button"
          :disabled="dirty || busy || loading"
          @click="freeze"
        >
          {{ mt('snapshot') }}
        </button>
      </div>
      <div class="annotation-tools">
        <button
          class="button small"
          type="button"
          :disabled="!editable || dirty || !!activeJob"
          @click="check"
        >
          <Icon name="checkmark_circle" :size="14" />{{
            mt(hasCandidate ? 'annotationCheckCandidate' : 'annotationCheck')
          }}
        </button>
        <button
          class="button small"
          type="button"
          :disabled="!samReady || !samples.length"
          @click="sam('prelabel', false)"
        >
          {{ mt('annotationPrelabel') }} · {{ Math.min(samples.length, 100) }}
        </button>
        <button
          class="button small"
          type="button"
          :disabled="
            !samReady ||
            !image ||
            !visibleObjects.some(
              (row) => row.bbox && !row.polygon && !row.has_mask && row.review !== 'rejected',
            )
          "
          @click="sam('refine', true)"
        >
          {{ mt('annotationRefine') }}
        </button>
        <button
          v-if="currentObject?.bbox && currentObject.review !== 'rejected'"
          class="button small"
          type="button"
          :disabled="!samReady"
          @click="sam('prelabel', true, true)"
        >
          {{ mt('annotationExemplar') }}
        </button>
      </div>
      <div v-if="lastJob" class="annotation-job" role="status">
        <span class="status-tag" :class="lastJob.state">{{ lastJob.title }}</span>
        <span>{{ lastJob.message }}</span>
        <progress v-if="activeJob" :value="activeJob.progress" max="1" />
        <button
          v-if="activeJob"
          class="button small"
          type="button"
          @click="
            perform(async () => {
              if (activeJob) await store.cancelJob(activeJob.id)
            })
          "
        >
          {{ mt('cancel') }}
        </button>
      </div>
      <details v-if="geometry !== 'class'" class="sampling">
        <summary>{{ mt('annotationSamSettings') }}</summary>
        <div class="annotation-fields">
          <fieldset :disabled="busy || !!activeJob">
            <label>
              {{ mt('annotationScoreThreshold') }}
              <input v-model.number="scoreThreshold" type="number" min="0.01" max="1" step="0.01" />
            </label>
            <label>
              {{ mt('annotationMaskThreshold') }}
              <input
                v-model.number="maskThreshold"
                type="number"
                min="0.01"
                max="0.99"
                step="0.01"
              />
            </label>
          </fieldset>
        </div>
      </details>
      <details class="sampling">
        <summary>{{ mt('annotationSampling') }}</summary>
        <form class="annotation-fields" @submit.prevent="refresh({ reset: true, head: isHead })">
          <fieldset :disabled="dirty || loading">
            <label
              ><input v-model="allImages" type="checkbox" @change="changeSamplePage(0)" />{{
                mt('annotationAllImages')
              }}</label
            >
            <label v-if="!allImages"
              >{{ mt('annotationSampleCount')
              }}<input v-model.number="sampleCount" type="number" min="1" max="500"
            /></label>
            <label v-if="!allImages"
              >{{ mt('annotationGroupKey') }}<input v-model.trim="groupKey" required maxlength="40"
            /></label>
            <label v-if="!allImages"
              >{{ mt('annotationSeed')
              }}<input v-model.number="seed" type="number" min="0" max="2147483647"
            /></label>
            <button v-if="!allImages" class="button small" type="submit">
              {{ mt('annotationSample') }}
            </button>
            <template v-else>
              <button
                class="button small"
                type="button"
                :disabled="allOffset === 0"
                @click="changeSamplePage(-24)"
              >
                {{ mt('previousPage') }}
              </button>
              <button
                class="button small"
                type="button"
                :disabled="
                  allOffset + samples.length >= (store.datasetSamples[datasetId]?.total ?? 0)
                "
                @click="changeSamplePage(24)"
              >
                {{ mt('nextPage') }}
              </button>
            </template>
          </fieldset>
        </form>
      </details>
      <div v-if="history" class="image-nav">
        <button
          class="agent-icon-button"
          type="button"
          :title="`${mt('previousPage')} ([)`"
          :aria-label="mt('previousPage')"
          :disabled="loading || dirty || samples.findIndex((row) => row.id === imageId) <= 0"
          @click="step(-1)"
        >
          <Icon name="chevron_left" :size="16" />
        </button>
        <select
          :value="imageId"
          :aria-label="mt('images')"
          :disabled="loading || dirty"
          @change="refresh({ nextImage: ($event.target as HTMLSelectElement).value })"
        >
          <option v-if="image && !samples.some((row) => row.id === imageId)" :value="imageId">
            {{ image.image.file }}
          </option>
          <option v-for="row in samples" :key="row.id" :value="row.id" :title="row.group">
            {{ row.file }}
          </option>
        </select>
        <button
          class="agent-icon-button"
          type="button"
          :title="`${mt('nextPage')} (])`"
          :aria-label="mt('nextPage')"
          :disabled="
            loading || dirty || samples.findIndex((row) => row.id === imageId) >= samples.length - 1
          "
          @click="step(1)"
        >
          <Icon name="chevron_right" :size="16" />
        </button>
        <span v-if="image" class="mono">{{ image.image.width }} × {{ image.image.height }}</span>
      </div>
      <div v-if="image" class="review">
        <div v-if="classMismatch || (isHead && !classes.length)" role="status">
          <span v-if="classMismatch" class="status-tag failed class-mismatch">
            {{ mt('annotationClassMismatch') }} · {{ mt('datasets') }} {{ classes.join('、') }} ·
            {{ mt('annotation_spec') }} {{ specClasses?.join('、') }}
          </span>
          <span v-else class="status-tag">{{ mt('annotationSpecRequired') }}</span>
        </div>
        <div class="review-tools">
          <div class="draw-tools">
            <button
              class="agent-icon-button"
              type="button"
              :class="{ active: mode === 'select' }"
              :title="`${mt('annotationSelect')} (Esc)`"
              :aria-label="mt('annotationSelect')"
              :disabled="!canAnnotate"
              @click="changeMode('select')"
            >
              <Icon name="cursor" :size="16" />
            </button>
            <button
              v-if="geometry !== 'class'"
              class="agent-icon-button"
              type="button"
              :class="{ active: mode === geometry }"
              :title="`${mt(geometry)} (${geometry === 'box' ? 'B' : 'P'})`"
              :aria-label="mt(geometry)"
              :disabled="!canAnnotate"
              @click="changeMode(geometry)"
            >
              <Icon name="draw_shape" :size="16" />
            </button>
          </div>
          <div class="palette" :aria-label="mt('annotationClass')">
            <button
              v-for="(label, index) in classes"
              :key="label"
              class="palette-chip"
              type="button"
              :class="{ active: classId === index }"
              :aria-pressed="classId === index"
              @click="classId = index"
            >
              <i :style="{ backgroundColor: classColor(index) }" />{{ label }}
            </button>
          </div>
        </div>
        <div class="review-footer">
          <select
            :value="selected"
            :aria-label="mt('objects')"
            @change="selectObject(($event.target as HTMLSelectElement).value)"
          >
            <option value="">{{ mt('annotationSelectObject') }}</option>
            <option v-for="(row, index) in visibleObjects" :key="row.id" :value="row.id">
              {{ index + 1 }} · {{ classLabel(row.class_id) }} ·
              {{ mt(invalidObjects.get(row.id) ?? row.review) }}
            </option>
          </select>
          <template v-if="currentObject">
            <span class="status-tag" :class="currentObject.review">{{
              mt(currentObject.review)
            }}</span>
            <span>{{ mt(currentObject.source) }}</span>
            <span v-if="selectedIssue" class="status-tag failed">{{ mt(selectedIssue) }}</span>
            <span v-if="currentObject.score != null" class="mono"
              >{{ (currentObject.score * 100).toFixed(0) }}%</span
            >
          </template>
          <div class="annotation-tools">
            <button
              class="button small"
              type="button"
              :title="`${mt('annotationAccept')} (A)`"
              :disabled="!canAnnotate || !currentObject || !!selectedIssue"
              @click="review('accepted')"
            >
              {{ mt('annotationAccept') }}
            </button>
            <button
              class="button small"
              type="button"
              :title="`${mt('annotationReject')} (X)`"
              :disabled="!canAnnotate || !currentObject"
              @click="review('rejected')"
            >
              {{ mt('annotationReject') }}
            </button>
            <button
              class="button small"
              type="button"
              :disabled="!canAnnotate || (!currentObject && geometry !== 'class')"
              @click="applyClass"
            >
              {{ mt('annotationApplyClass') }}
            </button>
          </div>
          <label
            v-if="geometry !== 'class' && !visibleObjects.some((row) => row.review !== 'rejected')"
          >
            <input v-model="reviewedEmpty" type="checkbox" :disabled="!canAnnotate" />{{
              mt('annotationConfirmEmpty')
            }}
          </label>
          <label v-if="image.issues.some((issue) => issue.code === 'model_false_positive')">
            <input v-model="acknowledge" type="checkbox" :disabled="!canAnnotate" />{{
              mt('annotationConfirmPredictions')
            }}
          </label>
          <div class="save-tools">
            <span v-if="invalidObjects.size" class="status-tag failed" role="status">
              {{ mt('annotationDraftIssues') }} {{ invalidObjects.size }}
            </span>
            <button v-if="dirty" class="button small" type="button" @click="clearDraft">
              {{ mt('annotationDiscard') }}
            </button>
            <button
              class="button primary small"
              type="button"
              :disabled="!canSave"
              :title="`${mt('annotationSave')} (Ctrl+S)`"
              @click="save"
            >
              {{ mt('annotationSave') }}
            </button>
          </div>
        </div>
        <AnnotationCanvas
          :key="imageId + ':' + datasetId"
          :image="image"
          :objects="visibleObjects"
          :selected="selected"
          :mode="mode"
          :editable="canAnnotate"
          :invalid-objects="invalidObjects"
          :issue="activeIssue"
          @select="selectObject"
          @draw="draw"
          @modify="modify"
        />
      </div>
      <section v-if="queue" class="queue">
        <header>
          <strong>{{ mt('annotationQueue') }}</strong>
          <span class="status-tag">{{ queue.total }}</span>
          <div class="spacer" />
          <button
            class="agent-icon-button"
            type="button"
            :title="mt('previousPage')"
            :aria-label="mt('previousPage')"
            :disabled="dirty || loading || queueOffset === 0"
            @click="pageQueue(-50)"
          >
            <Icon name="chevron_left" :size="15" />
          </button>
          <button
            class="agent-icon-button"
            type="button"
            :title="mt('nextPage')"
            :aria-label="mt('nextPage')"
            :disabled="dirty || loading || queueOffset + 50 >= queue.total"
            @click="pageQueue(50)"
          >
            <Icon name="chevron_right" :size="15" />
          </button>
        </header>
        <div v-if="queue.issues.length" class="queue-list">
          <button
            v-for="(issue, index) in queue.issues"
            :key="index"
            type="button"
            :disabled="dirty || loading"
            :class="{
              active:
                issue.image_id === activeIssue?.image_id &&
                issue.code === activeIssue.code &&
                issue.object_ids?.join() === activeIssue.object_ids?.join(),
            }"
            @click="jump(issue)"
          >
            <span>{{ mt(issue.code) }}</span
            ><span class="mono">{{ issue.image_id }}</span>
            <span v-if="classLabel(issue.class_id)">{{ classLabel(issue.class_id) }}</span>
          </button>
        </div>
        <span v-else class="clear-queue">{{ mt('annotationQueueEmpty') }}</span>
      </section>
    </template>
    <AnnotationSpecDialog
      v-if="task"
      v-model="specOpen"
      :task-id="task.id"
      :task-type="task.task_type"
      :task-classes="task.classes ?? []"
      :spec="spec"
      @saved="onSpecSaved"
    />
  </div>
</template>

<style scoped src="./views.css"></style>
<style scoped>
.annotation-head,
.revision-line,
.annotation-tools,
.annotation-job,
.spec-summary,
.sampling fieldset,
.review-tools,
.review-footer,
.image-nav,
.annotation-fields,
.queue header,
.save-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}
.annotation-head {
  justify-content: space-between;
  padding: 10px;
  border: 1px solid var(--yz-border);
  border-radius: 9px;
}
.annotation-head strong {
  display: block;
  margin-bottom: 4px;
}
.spec-summary,
.revision-line,
.annotation-job,
.queue,
.review-footer,
.image-nav {
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.annotation-fields {
  align-items: flex-end;
}
.annotation-fields label {
  display: grid;
  gap: 4px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.annotation-fields label:has(input[type='checkbox']) {
  display: inline-flex;
  align-items: center;
}
.annotation-fields > label {
  flex: 1 1 130px;
  min-width: 0;
}
select,
input:not([type='checkbox']) {
  min-width: 0;
  border: 1px solid var(--yz-border);
  border-radius: 6px;
  background: var(--yz-bg);
  color: var(--yz-text);
  padding: 6px;
}
.sampling {
  border-bottom: 1px solid var(--yz-border);
  padding: 3px 0 8px;
}
.sampling summary {
  cursor: pointer;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.sampling fieldset {
  border: 0;
  margin: 8px 0 0;
  padding: 0;
  align-items: end;
}
.sampling input:not([type='checkbox']) {
  width: 82px;
}
.image-nav {
  flex-wrap: nowrap;
}
.image-nav select {
  flex: 1;
}
.image-nav .mono {
  white-space: nowrap;
}
.review {
  display: grid;
  min-width: 0;
  gap: 8px;
}
.class-mismatch {
  min-height: 20px;
  height: auto;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.review-tools {
  background: var(--yz-subtle);
  border-radius: 8px;
  padding: 5px;
}
.draw-tools,
.palette {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}
.palette-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--yz-text);
  padding: 3px 6px;
  border-radius: 5px;
  cursor: pointer;
}
.palette-chip.active,
.agent-icon-button.active {
  border-color: var(--yz-border-strong);
  background: var(--yz-accent-soft);
}
.palette-chip i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.save-tools,
.spacer {
  margin-left: auto;
}
.queue {
  display: grid;
  gap: 6px;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  padding: 8px;
}
.queue header strong {
  color: var(--yz-text);
}
.queue-list {
  max-height: 230px;
  overflow: auto;
  display: grid;
  gap: 3px;
}
.queue-list button {
  display: flex;
  gap: 6px;
  text-align: left;
  border: 0;
  background: var(--yz-subtle);
  border-radius: 5px;
  color: var(--yz-text);
  padding: 6px;
  cursor: pointer;
}
.queue-list button:hover,
.queue-list button.active {
  background: var(--yz-accent-soft);
}
.error {
  margin: 0;
  color: var(--yz-error);
}
</style>
