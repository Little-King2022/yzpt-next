<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../../app/Icon.vue'
import { confirmAction } from '../../app/confirm'
import type { components } from '../../api/schema'
import { useModelops } from '../../stores/modelops'
import AnnotationCanvas from '../annotations/AnnotationCanvas.vue'
import CvJobDetails from '../CvJobDetails.vue'
import AnnotationSpecDialog from '../annotations/AnnotationSpecDialog.vue'
import {
  annotationApi,
  type AnnotationDiff,
  type AnnotationEdit,
  type AnnotationImage,
  type AnnotationIssue,
  type AnnotationObject,
  type AnnotationQueue,
  type AnnotationSample,
  type AnnotationSpec,
  type GeometryEdit,
} from '../annotations/api'
import { classColor, draftObjectIssue, reviewClasses } from '../annotations/geometry'
import { mt, mtOr } from '../zh-CN'

type Schemas = components['schemas']
type Mode = 'select' | 'box' | 'polygon'
type InspectorTab = 'queue' | 'objects'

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
const queueCode = ref<AnnotationIssue['code'] | ''>('')
const activeIssue = ref<AnnotationIssue>()
const image = ref<AnnotationImage>()
const imageId = ref('')
const selected = ref('')
const mode = ref<Mode>('select')
const classId = ref(0)
const showAnnotations = ref(true)
const inspectorTab = ref<InspectorTab>('queue')
const userChoseTab = ref(false)
const reviewedEmpty = ref(false)
const acknowledge = ref(false)
const edits = ref<Record<string, AnnotationEdit>>({})
const draftClasses = ref<string[]>()
const error = ref('')
const busy = ref(false)
const loading = ref(false)
const visited = ref(store.view === 'annotations')

const canvasRef = ref<InstanceType<typeof AnnotationCanvas>>()
const foldWrapRef = ref<HTMLElement>()
const samDetailsRef = ref<HTMLDetailsElement>()
const samplingDetailsRef = ref<HTMLDetailsElement>()

let nextDraft = 0
let loadSequence = 0
let queueSequence = 0

const dirty = computed(
  () =>
    Object.keys(edits.value).length > 0 ||
    reviewedEmpty.value !== (image.value?.reviewed_empty ?? false) ||
    acknowledge.value,
)
const editCount = computed(() => Object.keys(edits.value).length)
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

const pendingObjectCount = computed(
  () =>
    visibleObjects.value.filter(
      (row) => row.review === 'unreviewed' || row.review === 'flagged',
    ).length,
)
const objectStats = computed(() => {
  let done = 0
  let pending = 0
  let rejected = 0
  for (const row of visibleObjects.value) {
    if (row.review === 'rejected') rejected += 1
    else if (row.review === 'accepted' || row.review === 'corrected') done += 1
    else pending += 1
  }
  return { done, pending, rejected }
})

const currentSampleIndex = computed(() =>
  samples.value.findIndex((row) => row.id === imageId.value),
)
const hasNextTarget = computed(() => {
  if (currentSampleIndex.value >= 0 && currentSampleIndex.value < samples.value.length - 1) {
    return true
  }
  return (queue.value?.issues ?? []).some((row) => row.image_id !== imageId.value)
})
const queueCountsEntries = computed(
  () => Object.entries(queue.value?.counts ?? {}) as [AnnotationIssue['code'], number][],
)
const queueTotalAll = computed(() =>
  queueCountsEntries.value.reduce((sum, [, count]) => sum + count, 0),
)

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
const activeClassLabel = computed(() => classes.value[classId.value] ?? '')

const classLabel = (index: number | null | undefined) =>
  index == null ? '' : (classes.value[index] ?? '')
const basename = (path: string) => path.split('/').at(-1) || path
function issueSeverity(code: AnnotationIssue['code']): 'failed' | 'attention' | 'neutral' {
  if (
    code === 'out_of_bounds' ||
    code === 'invalid_polygon' ||
    code === 'invalid_box' ||
    code === 'class_inconsistency'
  ) {
    return 'failed'
  }
  if (code === 'needs_review') return 'neutral'
  return 'attention'
}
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
      annotationApi.queue(id, target, queueOffset.value, queueCode.value || undefined),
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
    if (options.reset) userChoseTab.value = false
    if (!userChoseTab.value) {
      const hasQueueItems =
        findings.total > 0 || Object.values(findings.counts ?? {}).some((count) => count > 0)
      inspectorTab.value = hasQueueItems ? 'queue' : 'objects'
    }
  } catch (cause) {
    if (loadSequence === sequence) error.value = describeError(cause)
  } finally {
    if (loadSequence === sequence) loading.value = false
  }
}
async function loadQueueOnly() {
  const id = datasetId.value
  if (!id || !revision.value) return
  const sequence = ++queueSequence
  loading.value = true
  try {
    const findings = await annotationApi.queue(
      id,
      revision.value,
      queueOffset.value,
      queueCode.value || undefined,
    )
    if (queueSequence !== sequence || datasetId.value !== id) return
    queue.value = findings
  } catch (cause) {
    if (queueSequence === sequence) error.value = describeError(cause)
  } finally {
    if (queueSequence === sequence) loading.value = false
  }
}
function selectQueueCode(code: AnnotationIssue['code'] | '') {
  if (queueCode.value === code) return
  queueCode.value = code
  queueOffset.value = 0
  void loadQueueOnly()
}
function switchInspector(tab: InspectorTab) {
  inspectorTab.value = tab
  userChoseTab.value = true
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
  queueCode.value = ''
  revision.value = 0
  userChoseTab.value = false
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
  () => store.pendingAnnotationTarget,
  (target) => {
    if (!target || store.view !== 'annotations') return
    store.pendingAnnotationTarget = null
    if (dirty.value) return
    visited.value = true
    void loadSpec()
    if (datasetId.value !== target.datasetId) {
      datasetId.value = target.datasetId
      void refresh({ reset: true, nextImage: target.imageId })
    } else {
      void refresh({ nextImage: target.imageId })
    }
  },
  { immediate: true },
)
watch(
  () => lastJob.value?.state,
  (state, previous) => {
    if (state === 'succeeded' && previous && previous !== 'succeeded' && !dirty.value) {
      userChoseTab.value = false
      void refresh({ head: isHead.value })
    }
  },
)

function closeFolds() {
  if (samDetailsRef.value) samDetailsRef.value.open = false
  if (samplingDetailsRef.value) samplingDetailsRef.value.open = false
}
function onToggleFold(which: 'sam' | 'sampling', event: Event) {
  const details = event.target as HTMLDetailsElement
  if (!details.open) return
  const other = which === 'sam' ? samplingDetailsRef.value : samDetailsRef.value
  if (other) other.open = false
}
function onWindowPointerDown(event: PointerEvent) {
  if (!foldWrapRef.value) return
  if (!foldWrapRef.value.contains(event.target as Node | null)) closeFolds()
}
onMounted(() => window.addEventListener('pointerdown', onWindowPointerDown))
onBeforeUnmount(() => window.removeEventListener('pointerdown', onWindowPointerDown))

function selectObject(id: string) {
  selected.value = id
  const row = visibleObjects.value.find((obj) => obj.id === id)
  if (row && classLabel(row.class_id)) classId.value = row.class_id
}
function inspectObject(row: AnnotationObject) {
  selectObject(row.id)
  if (row.review !== 'rejected') canvasRef.value?.focusObject(row.id)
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
function reviewObject(id: string, next: 'accepted' | 'rejected') {
  if (!canAnnotate.value) return
  const targetObj = visibleObjects.value.find((row) => row.id === id)
  if (!targetObj) return
  if (next === 'accepted' && (edits.value[id]?.review === 'corrected' || invalidObjects.value.has(id))) {
    return
  }
  if (id.startsWith('new-')) {
    const copy = { ...edits.value }
    delete copy[id]
    edits.value = copy
    if (selected.value === id) selected.value = ''
    return
  }
  edits.value = { ...edits.value, [id]: { id, review: next } }
}
function review(next: 'accepted' | 'rejected') {
  if (!currentObject.value) return
  reviewObject(currentObject.value.id, next)
}
function acceptAllPending() {
  if (!canAnnotate.value) return
  const next = { ...edits.value }
  for (const row of visibleObjects.value) {
    if (row.review === 'unreviewed' || row.review === 'flagged') {
      next[row.id] = { id: row.id, review: 'accepted' }
    }
  }
  edits.value = next
}
function restoreObject(id: string) {
  if (!canAnnotate.value) return
  const original = image.value?.objects.find((row) => row.id === id)
  const copy = { ...edits.value }
  if (original && original.review !== 'rejected') {
    delete copy[id]
  } else {
    copy[id] = { id, review: 'accepted' }
  }
  edits.value = copy
  selected.value = id
}
function clearDraft() {
  reviewedEmpty.value = image.value?.reviewed_empty ?? false
  acknowledge.value = false
  edits.value = {}
  mode.value = 'select'
}
function resolveNextImageId(): string {
  const index = currentSampleIndex.value
  if (index >= 0 && index < samples.value.length - 1) return samples.value[index + 1]!.id
  const nextIssue = (queue.value?.issues ?? []).find((row) => row.image_id !== imageId.value)
  return nextIssue?.image_id ?? imageId.value
}
function save(advance = false) {
  if (!canSave.value || !image.value) return
  const nextTarget = advance ? resolveNextImageId() : imageId.value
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
    await refresh({ head: true, nextImage: nextTarget })
    void store.refreshDetail().catch(() => {})
    ElMessage.success(mt('annotationSaved'))
  })
}
function chooseRevision(event: Event) {
  revision.value = Number((event.target as HTMLSelectElement).value)
  queueOffset.value = 0
  queueCode.value = ''
  void refresh()
}
function jump(issue: AnnotationIssue) {
  if (!dirty.value) void refresh({ issue })
}
function step(delta: number) {
  if (dirty.value || loading.value) return
  const index = currentSampleIndex.value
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
  void loadQueueOnly()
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
function submitSampling() {
  closeFolds()
  void refresh({ reset: true, head: isHead.value })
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
  else if (key === 'h') showAnnotations.value = !showAnnotations.value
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
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div v-if="!datasets.length" class="empty">
      <Icon name="image_multiple" :size="26" />
      <span>{{ mt('noDatasets') }}</span>
      <button class="button primary small" type="button" @click="store.openView('datasets')">
        {{ mt('dataTab') }}
      </button>
    </div>
    <template v-else>
      <header class="annotation-header">
        <div class="header-group">
          <select
            v-model="datasetId"
            class="cv-select dataset-select"
            :aria-label="mt('datasets')"
            :disabled="dirty || busy"
          >
            <option v-for="item in datasets" :key="item.id" :value="item.id">
              {{ item.name }}
            </option>
          </select>
          <select
            class="cv-select revision-select"
            :value="revision"
            :aria-label="mt('annotationRevision')"
            :disabled="dirty || busy || loading"
            @change="chooseRevision"
          >
            <option
              v-for="item in [...(history?.revisions ?? [])].reverse()"
              :key="item.revision"
              :value="item.revision"
            >
              r{{ item.revision }} · {{ mtOr(item.operation ?? 'import') }} ·
              {{ mtOr(item.source) }}
            </option>
          </select>
          <button
            class="agent-icon-button small"
            type="button"
            :title="mt('annotationLatest')"
            :aria-label="mt('annotationLatest')"
            :disabled="dirty || busy || loading"
            @click="refresh({ head: true })"
          >
            <Icon name="arrow_sync" :size="15" />
          </button>
          <div v-if="currentRecord" class="revision-line">
            <span
              class="status-tag mono"
              :title="
                currentRecord.parent_revision
                  ? `← r${currentRecord.parent_revision} · ${currentRecord.sha256}`
                  : currentRecord.sha256
              "
              >r{{ revision }}</span
            >
            <span v-if="difference" class="diff-pill mono">
              +{{ difference.added }} · ~{{ difference.changed }} · −{{ difference.rejected }}
            </span>
            <span v-if="history?.accepted_revision === revision" class="status-tag passed">
              {{ mt('annotationAcceptedRevision') }}
            </span>
          </div>
        </div>
        <div class="header-group header-actions">
          <div v-if="spec" class="spec-summary">
            <span class="status-tag">{{ mt(spec.geometry) }}</span>
            <span v-for="row in spec.classes" :key="row.name" class="status-tag"
              >{{ row.name }} · {{ row.target_count }}</span
            >
          </div>
          <button
            class="button small"
            :class="{ 'spec-needed': !spec }"
            type="button"
            @click="specOpen = true"
          >
            {{ mt(spec ? 'annotationEditSpec' : 'annotationCreateSpec') }}
          </button>
          <template v-if="currentRecord">
            <span class="header-sep" aria-hidden="true" />
            <button
              class="button small"
              type="button"
              :disabled="dirty || busy || loading"
              @click="accept"
            >
              {{ mt('annotationAcceptRevision') }}
            </button>
            <button
              class="button small freeze-btn"
              type="button"
              :disabled="dirty || busy || loading"
              @click="freeze"
            >
              {{ mt('snapshot') }}
            </button>
          </template>
        </div>
      </header>

      <div class="annotation-strip">
        <div class="annotation-tools">
          <button
            class="button small"
            type="button"
            :disabled="!editable || dirty || !!activeJob"
            @click="check"
          >
            <Icon name="checkmark_circle" :size="15" />
            <span>{{ mt(hasCandidate ? 'annotationCheckCandidate' : 'annotationCheck') }}</span>
          </button>
          <button
            v-if="geometry !== 'class'"
            class="button small"
            type="button"
            :disabled="!samReady || !samples.length"
            @click="sam('prelabel', false)"
          >
            <Icon name="sparkle" :size="15" />
            <span>{{ mt('annotationPrelabel') }} · {{ Math.min(samples.length, 100) }}</span>
          </button>
          <button
            v-if="geometry !== 'class'"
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
            <Icon name="wand" :size="15" />
            <span>{{ mt('annotationRefine') }}</span>
          </button>
          <button
            v-if="currentObject?.bbox && currentObject.review !== 'rejected'"
            class="button small"
            type="button"
            :disabled="!samReady"
            @click="sam('prelabel', true, true)"
          >
            <Icon name="target" :size="15" />
            <span>{{ mt('annotationExemplar') }}</span>
          </button>
        </div>

        <div ref="foldWrapRef" class="inline-folds">
          <details
            v-if="geometry !== 'class'"
            ref="samDetailsRef"
            class="fold-menu"
            @toggle="onToggleFold('sam', $event)"
          >
            <summary class="fold-trigger">
              <Icon name="settings" :size="14" />
              <span>{{ mt('annotationSamSettings') }}</span>
            </summary>
            <div class="fold-panel annotation-fields">
              <fieldset :disabled="busy || !!activeJob">
                <label>
                  {{ mt('annotationScoreThreshold') }}
                  <input
                    v-model.number="scoreThreshold"
                    type="number"
                    min="0.01"
                    max="1"
                    step="0.01"
                  />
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

          <details
            ref="samplingDetailsRef"
            class="fold-menu"
            @toggle="onToggleFold('sampling', $event)"
          >
            <summary class="fold-trigger">
              <Icon name="slide_grid" :size="14" />
              <span>{{ mt('annotationSampling') }}</span>
              <span class="fold-badge mono">{{
                allImages ? mt('annotationAll') : `${mt('annotationSampled')} ${sampleCount}`
              }}</span>
            </summary>
            <form class="fold-panel annotation-fields" @submit.prevent="submitSampling">
              <fieldset :disabled="dirty || loading">
                <label class="checkbox-field">
                  <input v-model="allImages" type="checkbox" @change="changeSamplePage(0)" />
                  <span>{{ mt('annotationAllImages') }}</span>
                </label>
                <template v-if="!allImages">
                  <label>
                    {{ mt('annotationSampleCount') }}
                    <input v-model.number="sampleCount" type="number" min="1" max="500" />
                  </label>
                  <label>
                    {{ mt('annotationGroupKey') }}
                    <input v-model.trim="groupKey" required maxlength="40" />
                  </label>
                  <label>
                    {{ mt('annotationSeed') }}
                    <input v-model.number="seed" type="number" min="0" max="2147483647" />
                  </label>
                  <button class="button primary small" type="submit">
                    {{ mt('annotationSample') }}
                  </button>
                </template>
                <div v-else class="fold-pages">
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
                </div>
              </fieldset>
            </form>
          </details>
        </div>
      </div>

      <div
        v-if="lastJob && (activeJob || lastJob.state === 'failed')"
        class="annotation-job"
        role="status"
      >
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
        <CvJobDetails v-if="lastJob.state === 'failed'" :key="lastJob.id" :job="lastJob" />
      </div>

      <div class="annotation-studio-wrap">
        <div class="annotation-studio">
          <div v-if="image" class="review canvas-shell">
            <div
              v-if="classMismatch || (isHead && !classes.length) || !isHead"
              role="status"
              class="shell-alert"
            >
              <span v-if="classMismatch" class="status-tag failed class-mismatch">
                {{ mt('annotationClassMismatch') }} · {{ mt('datasets') }} {{ classes.join('、') }}
                · {{ mt('annotation_spec') }} {{ specClasses?.join('、') }}
              </span>
              <span v-else-if="isHead && !classes.length" class="status-tag attention">
                {{ mt('annotationSpecRequired') }}
              </span>
              <div v-else-if="!isHead" class="readonly-banner">
                <span class="status-tag">{{ mt('annotationReadOnlyRevision') }} r{{ revision }}</span>
                <button
                  type="button"
                  class="button small"
                  :disabled="dirty || busy || loading"
                  @click="refresh({ head: true })"
                >
                  <Icon name="arrow_sync" :size="14" />
                  <span>{{ mt('annotationLatest') }}</span>
                </button>
              </div>
            </div>

            <div class="review-tools">
              <div class="tool-segment">
                <button
                  class="seg-btn"
                  type="button"
                  :class="{ active: mode === 'select' }"
                  :title="`${mt('annotationSelect')} (Esc)`"
                  :aria-label="mt('annotationSelect')"
                  :disabled="!canAnnotate"
                  @click="changeMode('select')"
                >
                  <Icon name="cursor" :size="15" />
                  <span>{{ mt('annotationSelectShort') }}</span>
                </button>
                <button
                  v-if="geometry !== 'class'"
                  class="seg-btn"
                  type="button"
                  :class="{ active: mode === geometry }"
                  :title="`${mt(geometry)} (${geometry === 'box' ? 'B' : 'P'})`"
                  :aria-label="mt(geometry)"
                  :disabled="!canAnnotate"
                  @click="changeMode(geometry)"
                >
                  <Icon name="draw_shape" :size="15" />
                  <span>{{ mt(geometry) }}</span>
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

              <button
                type="button"
                class="button small overlay-toggle"
                :class="{ active: showAnnotations }"
                :aria-pressed="showAnnotations"
                title="H"
                @click="showAnnotations = !showAnnotations"
              >
                <Icon :name="showAnnotations ? 'eye' : 'eye_off'" :size="15" />
                <span>{{ mt(showAnnotations ? 'showOverlay' : 'originalImage') }}</span>
              </button>

              <div v-if="history" class="image-nav">
                <button
                  class="agent-icon-button small"
                  type="button"
                  :title="`${mt('previousPage')} ([)`"
                  :aria-label="mt('previousPage')"
                  :disabled="loading || dirty || currentSampleIndex <= 0"
                  @click="step(-1)"
                >
                  <Icon name="chevron_left" :size="15" />
                </button>
                <select
                  class="cv-select"
                  :value="imageId"
                  :aria-label="mt('images')"
                  :disabled="loading || dirty"
                  @change="refresh({ nextImage: ($event.target as HTMLSelectElement).value })"
                >
                  <option
                    v-if="image && !samples.some((row) => row.id === imageId)"
                    :value="imageId"
                    :title="image.image.file"
                  >
                    {{ basename(image.image.file) }}
                  </option>
                  <option v-for="row in samples" :key="row.id" :value="row.id" :title="row.file">
                    {{ basename(row.file) }}
                  </option>
                </select>
                <button
                  class="agent-icon-button small"
                  type="button"
                  :title="`${mt('nextPage')} (])`"
                  :aria-label="mt('nextPage')"
                  :disabled="
                    loading ||
                    dirty ||
                    currentSampleIndex < 0 ||
                    currentSampleIndex >= samples.length - 1
                  "
                  @click="step(1)"
                >
                  <Icon name="chevron_right" :size="15" />
                </button>
                <span v-if="currentSampleIndex >= 0" class="mono nav-count">
                  {{ currentSampleIndex + 1 }}/{{ samples.length }}
                </span>
                <span class="mono nav-dims">{{ image.image.width }} × {{ image.image.height }}</span>
              </div>
            </div>

            <AnnotationCanvas
              ref="canvasRef"
              :key="imageId + ':' + datasetId"
              :image="image"
              :objects="visibleObjects"
              :selected="selected"
              :mode="mode"
              :editable="canAnnotate"
              :invalid-objects="invalidObjects"
              :issue="activeIssue"
              :show-annotations="showAnnotations"
              :active-class-label="activeClassLabel"
              @select="selectObject"
              @draw="draw"
              @modify="modify"
            />

            <div class="review-footer">
              <div class="footer-left">
                <select
                  class="cv-select object-select"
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
                  <span class="meta-source">{{ mt(currentObject.source) }}</span>
                  <span v-if="selectedIssue" class="status-tag failed">{{ mt(selectedIssue) }}</span>
                  <span v-if="currentObject.score != null" class="mono meta-score"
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
                    <Icon name="checkmark" :size="14" />
                    <span>{{ mt('annotationAccept') }}</span>
                  </button>
                  <button
                    class="button small"
                    type="button"
                    :title="`${mt('annotationReject')} (X)`"
                    :disabled="!canAnnotate || !currentObject"
                    @click="review('rejected')"
                  >
                    <Icon name="dismiss" :size="14" />
                    <span>{{ mt('annotationReject') }}</span>
                  </button>
                  <button
                    v-if="
                      classes.length > 1 ||
                      geometry === 'class' ||
                      (currentObject && currentObject.class_id !== classId)
                    "
                    class="button small"
                    type="button"
                    :disabled="!canAnnotate || (!currentObject && geometry !== 'class')"
                    @click="applyClass"
                  >
                    <Icon name="tag" :size="14" />
                    <span>{{ mt('annotationApplyClass') }}</span>
                  </button>
                  <button
                    v-if="canAnnotate && pendingObjectCount > 0 && !invalidObjects.size"
                    class="button small"
                    type="button"
                    @click="acceptAllPending"
                  >
                    <Icon name="checkmark_circle" :size="14" />
                    <span>{{ mt('annotationAcceptAll') }}</span>
                  </button>
                </div>
                <label
                  v-if="
                    geometry !== 'class' &&
                    !visibleObjects.some((row) => row.review !== 'rejected')
                  "
                  class="footer-check"
                >
                  <input v-model="reviewedEmpty" type="checkbox" :disabled="!canAnnotate" />
                  <span>{{ mt('annotationConfirmEmpty') }}</span>
                </label>
                <label
                  v-if="image.issues.some((issue) => issue.code === 'model_false_positive')"
                  class="footer-check"
                >
                  <input v-model="acknowledge" type="checkbox" :disabled="!canAnnotate" />
                  <span>{{ mt('annotationConfirmPredictions') }}</span>
                </label>
              </div>

              <div class="save-tools">
                <span v-if="invalidObjects.size" class="status-tag failed" role="status">
                  {{ mt('annotationDraftIssues') }} {{ invalidObjects.size }}
                </span>
                <span v-else-if="dirty" class="status-tag attention">
                  {{ mt('annotationUnsaved') }}
                  <template v-if="editCount"> · {{ editCount }}</template>
                </span>
                <button v-if="dirty" class="button small" type="button" @click="clearDraft">
                  {{ mt('annotationDiscard') }}
                </button>
                <button
                  class="button primary small"
                  type="button"
                  :disabled="!canSave"
                  :title="`${mt('annotationSave')} (Ctrl+S)`"
                  @click="save(false)"
                >
                  {{ mt('annotationSave') }}
                </button>
                <button
                  v-if="canSave && hasNextTarget"
                  class="button small"
                  type="button"
                  @click="save(true)"
                >
                  {{ mt('annotationSaveNext') }}
                </button>
              </div>
            </div>
          </div>

          <aside v-if="queue || image" class="inspector-panel">
            <header class="inspector-head">
              <div class="sub-switch" role="tablist">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="inspectorTab === 'queue'"
                  @click="switchInspector('queue')"
                >
                  <span>{{ mt('annotationQueueTab') }}</span>
                  <span v-if="queue" class="tab-count mono">{{ queueTotalAll }}</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="inspectorTab === 'objects'"
                  @click="switchInspector('objects')"
                >
                  <span>{{ mt('annotationObjectsTab') }}</span>
                  <span class="tab-count mono">{{ visibleObjects.length }}</span>
                </button>
              </div>

              <div v-if="inspectorTab === 'queue' && queue" class="queue-pager">
                <span class="mono"
                  >{{ queue.total ? queueOffset + 1 : 0 }}–{{
                    Math.min(queueOffset + queue.issues.length, queue.total)
                  }}
                  / {{ queue.total }}</span
                >
                <button
                  class="agent-icon-button small"
                  type="button"
                  :title="mt('previousPage')"
                  :aria-label="mt('previousPage')"
                  :disabled="dirty || loading || queueOffset === 0"
                  @click="pageQueue(-50)"
                >
                  <Icon name="chevron_left" :size="15" />
                </button>
                <button
                  class="agent-icon-button small"
                  type="button"
                  :title="mt('nextPage')"
                  :aria-label="mt('nextPage')"
                  :disabled="dirty || loading || queueOffset + 50 >= queue.total"
                  @click="pageQueue(50)"
                >
                  <Icon name="chevron_right" :size="15" />
                </button>
              </div>
            </header>

            <div v-if="inspectorTab === 'queue'" class="inspector-body">
              <div
                v-if="queueCountsEntries.length"
                class="issue-chips"
                role="listbox"
                :aria-label="mt('annotationQueueTab')"
              >
                <button
                  type="button"
                  role="option"
                  class="filter-chip"
                  :class="{ active: !queueCode }"
                  :aria-selected="!queueCode"
                  @click="selectQueueCode('')"
                >
                  <span>{{ mt('annotationIssueAll') }}</span>
                  <span class="mono">{{ queueTotalAll }}</span>
                </button>
                <button
                  v-for="[code, count] in queueCountsEntries"
                  :key="code"
                  type="button"
                  role="option"
                  class="filter-chip"
                  :class="[issueSeverity(code), { active: queueCode === code }]"
                  :aria-selected="queueCode === code"
                  @click="selectQueueCode(code)"
                >
                  <span>{{ mt(code) }}</span>
                  <span class="mono">{{ count }}</span>
                </button>
              </div>

              <div v-if="queue?.issues.length" class="inspector-list queue-list">
                <button
                  v-for="(issue, index) in queue.issues"
                  :key="index"
                  type="button"
                  class="queue-item"
                  :disabled="dirty || loading"
                  :class="{
                    active:
                      issue.image_id === activeIssue?.image_id &&
                      issue.code === activeIssue.code &&
                      issue.object_ids?.join() === activeIssue.object_ids?.join(),
                  }"
                  @click="jump(issue)"
                >
                  <span class="status-tag" :class="issueSeverity(issue.code)">{{
                    mt(issue.code)
                  }}</span>
                  <span class="item-file" :title="issue.file || issue.image_id">{{
                    basename(issue.file || issue.image_id)
                  }}</span>
                  <span v-if="classLabel(issue.class_id)" class="status-tag">{{
                    classLabel(issue.class_id)
                  }}</span>
                </button>
              </div>
              <div v-else class="inspector-empty">
                <Icon name="checkmark_circle" :size="20" />
                <span>{{ mt('annotationQueueEmpty') }}</span>
              </div>
            </div>

            <div v-else class="inspector-body">
              <div v-if="visibleObjects.length" class="object-summary">
                <span class="status-tag passed">{{ mt('accepted') }} {{ objectStats.done }}</span>
                <span class="status-tag attention"
                  >{{ mt('unreviewed') }} {{ objectStats.pending }}</span
                >
                <span v-if="objectStats.rejected" class="status-tag"
                  >{{ mt('rejected') }} {{ objectStats.rejected }}</span
                >
                <button
                  v-if="canAnnotate && pendingObjectCount > 0 && !invalidObjects.size"
                  type="button"
                  class="button small summary-accept"
                  @click="acceptAllPending"
                >
                  <Icon name="checkmark_circle" :size="14" />
                  <span>{{ mt('annotationAcceptAll') }}</span>
                </button>
              </div>

              <div v-if="visibleObjects.length" class="inspector-list object-list">
                <div
                  v-for="(row, index) in visibleObjects"
                  :key="row.id"
                  class="object-item"
                  :class="{
                    active: row.id === selected,
                    rejected: row.review === 'rejected',
                  }"
                  role="button"
                  tabindex="0"
                  @click="inspectObject(row)"
                  @keydown.enter.prevent="inspectObject(row)"
                >
                  <span class="mono item-idx">#{{ index + 1 }}</span>
                  <i
                    class="class-dot"
                    :style="{ backgroundColor: classColor(row.class_id) }"
                    aria-hidden="true"
                  />
                  <span class="item-name">{{ classLabel(row.class_id) || mt('annotationUnassignedClass') }}</span>
                  <span class="status-tag" :class="invalidObjects.has(row.id) ? 'failed' : row.review">
                    {{ mt(invalidObjects.get(row.id) ?? row.review) }}
                  </span>
                  <span v-if="row.score != null" class="mono item-score"
                    >{{ (row.score * 100).toFixed(0) }}%</span
                  >
                  <div v-if="canAnnotate" class="item-actions" @click.stop>
                    <template v-if="row.review !== 'rejected'">
                      <button
                        type="button"
                        class="agent-icon-button small"
                        :title="mt('annotationAccept')"
                        :aria-label="`${mt('annotationAccept')} #${index + 1}`"
                        :disabled="edits[row.id]?.review === 'corrected' || invalidObjects.has(row.id)"
                        @click="reviewObject(row.id, 'accepted')"
                      >
                        <Icon name="checkmark" :size="14" />
                      </button>
                      <button
                        type="button"
                        class="agent-icon-button small"
                        :title="mt('annotationReject')"
                        :aria-label="`${mt('annotationReject')} #${index + 1}`"
                        @click="reviewObject(row.id, 'rejected')"
                      >
                        <Icon name="dismiss" :size="14" />
                      </button>
                    </template>
                    <button
                      v-else
                      type="button"
                      class="agent-icon-button small"
                      :title="mt('annotationRestore')"
                      :aria-label="`${mt('annotationRestore')} #${index + 1}`"
                      @click="restoreObject(row.id)"
                    >
                      <Icon name="arrow_undo" :size="14" />
                    </button>
                  </div>
                </div>
              </div>
              <div v-else class="inspector-empty">
                <Icon name="shapes" :size="20" />
                <span>{{ mt('annotationNoObjects') }}</span>
              </div>
            </div>
          </aside>
        </div>
      </div>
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
.annotation-header,
.header-group,
.spec-summary,
.revision-line,
.annotation-strip,
.annotation-tools,
.inline-folds,
.annotation-job,
.review-tools,
.review-footer,
.footer-left,
.save-tools,
.image-nav,
.inspector-head,
.queue-pager,
.object-summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.annotation-header {
  justify-content: space-between;
  padding: 12px 14px;
  border: 1px solid var(--yz-border);
  border-radius: 12px;
  background: var(--yz-subtle);
}

.dataset-select {
  max-width: 210px;
}

.revision-select {
  max-width: 185px;
}

.header-sep {
  width: 1px;
  height: 18px;
  background: var(--yz-border);
}

.diff-pill {
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--yz-panel);
  border: 1px solid var(--yz-border);
  font-size: 11px;
  color: var(--yz-muted);
}

.spec-needed {
  border-color: var(--yz-accent);
  color: var(--yz-accent);
}

.freeze-btn {
  border-color: color-mix(in srgb, var(--yz-accent) 42%, var(--yz-border));
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
  font-weight: 500;
}

.annotation-strip {
  justify-content: space-between;
}

.inline-folds {
  margin-left: auto;
  gap: 8px;
}

.fold-menu {
  position: relative;
}

.fold-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 11px;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  background: var(--yz-panel);
  color: var(--yz-text);
  font-size: var(--yz-fs-xs);
  font-weight: 500;
  cursor: pointer;
  list-style: none;
  user-select: none;
}

.fold-trigger::-webkit-details-marker {
  display: none;
}

.fold-menu[open] .fold-trigger {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}

.fold-badge {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--yz-subtle);
  color: var(--yz-muted);
  font-size: 11px;
}

.fold-panel {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 30;
  min-width: 260px;
  padding: 12px;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow);
}

.annotation-fields fieldset {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  border: 0;
  margin: 0;
  padding: 0;
  align-items: end;
}

.annotation-fields label {
  display: grid;
  gap: 4px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}

.annotation-fields label.checkbox-field {
  grid-column: 1 / -1;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--yz-text);
  cursor: pointer;
}

.annotation-fields input:not([type='checkbox']) {
  width: 100%;
  min-width: 0;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--yz-border);
  border-radius: 7px;
  background: var(--yz-bg);
  color: var(--yz-text);
  font-size: var(--yz-fs-xs);
}

.annotation-fields fieldset .button {
  grid-column: 1 / -1;
  justify-self: end;
}

.fold-pages {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
  gap: 6px;
}

.annotation-studio-wrap {
  container-type: inline-size;
}

.annotation-studio {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}

@container (min-width: 900px) {
  .annotation-studio {
    grid-template-columns: minmax(0, 1fr) 310px;
    align-items: start;
    gap: 14px;
  }
}

.canvas-shell {
  display: grid;
  min-width: 0;
  border: 1px solid var(--yz-border);
  border-radius: 12px;
  overflow: hidden;
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
}

.shell-alert {
  padding: 8px 12px;
  border-bottom: 1px solid var(--yz-border);
  background: var(--yz-subtle);
}

.readonly-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.class-mismatch {
  min-height: 22px;
  height: auto;
  max-width: 100%;
  overflow-wrap: anywhere;
}

.review-tools {
  padding: 8px 12px;
  border-bottom: 1px solid var(--yz-border);
  background: var(--yz-subtle);
}

.tool-segment {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  background: var(--yz-panel);
}

.seg-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  cursor: pointer;
}

.seg-btn:hover:not(:disabled) {
  color: var(--yz-text);
}

.seg-btn.active {
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
  font-weight: 600;
}

.palette {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.palette-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--yz-border);
  border-radius: 999px;
  background: var(--yz-panel);
  color: var(--yz-text);
  font-size: var(--yz-fs-xs);
  cursor: pointer;
}

.palette-chip.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
  font-weight: 600;
}

.palette-chip i,
.class-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.overlay-toggle.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}

.image-nav {
  flex-wrap: nowrap;
  margin-left: auto;
  gap: 6px;
}

.image-nav select {
  max-width: 175px;
}

.nav-count,
.nav-dims,
.meta-source,
.meta-score {
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
  white-space: nowrap;
}

.review-footer {
  justify-content: space-between;
  padding: 9px 12px;
  border-top: 1px solid var(--yz-border);
  background: var(--yz-subtle);
}

.object-select {
  max-width: 195px;
}

.footer-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-text);
  cursor: pointer;
}

.save-tools {
  margin-left: auto;
}

.inspector-panel {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--yz-border);
  border-radius: 12px;
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
}

.inspector-head {
  justify-content: space-between;
}

.tab-count {
  margin-left: 4px;
  font-size: 11px;
  opacity: 0.8;
}

.queue-pager {
  margin-left: auto;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}

.inspector-body {
  display: grid;
  gap: 10px;
}

.issue-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 9px;
  border: 1px solid var(--yz-border);
  border-radius: 999px;
  background: var(--yz-subtle);
  color: var(--yz-text);
  font-size: 11px;
  cursor: pointer;
}

.filter-chip.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
  font-weight: 600;
}

.filter-chip.failed:not(.active) {
  border-color: color-mix(in srgb, var(--yz-error) 35%, var(--yz-border));
}

.filter-chip.attention:not(.active) {
  border-color: color-mix(in srgb, var(--yz-warning) 35%, var(--yz-border));
}

.inspector-list {
  display: grid;
  gap: 5px;
  max-height: 260px;
  overflow: auto;
}

@container (min-width: 900px) {
  .inspector-list {
    max-height: 430px;
  }
}

.queue-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--yz-subtle);
  color: var(--yz-text);
  font-size: var(--yz-fs-xs);
  text-align: left;
  cursor: pointer;
  transition: background 120ms var(--yz-ease), border-color 120ms var(--yz-ease);
}

.queue-item:hover:not(:disabled) {
  background: color-mix(in srgb, var(--yz-accent-soft) 50%, var(--yz-subtle));
}

.queue-item.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
}

.item-file,
.item-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.object-summary {
  padding-bottom: 4px;
}

.summary-accept {
  margin-left: auto;
}

.object-item {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 9px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--yz-subtle);
  font-size: var(--yz-fs-xs);
  cursor: pointer;
}

.object-item:hover {
  background: color-mix(in srgb, var(--yz-accent-soft) 45%, var(--yz-subtle));
}

.object-item.active {
  border-color: var(--yz-accent);
  background: var(--yz-accent-soft);
}

.object-item.rejected {
  opacity: 0.6;
}

.object-item.rejected .item-name {
  text-decoration: line-through;
}

.item-idx,
.item-score {
  color: var(--yz-muted);
  font-size: 11px;
}

.item-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
}

.inspector-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 22px 12px;
  border: 1px dashed var(--yz-border);
  border-radius: 9px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}

.status-tag.neutral {
  background: var(--yz-panel);
  color: var(--yz-muted);
  border: 1px solid var(--yz-border);
}

.error {
  margin: 0;
  color: var(--yz-error);
}
</style>
