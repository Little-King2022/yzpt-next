<script setup lang="ts">
import { computed, ref } from 'vue'
import AuthorizedImage from '../../agentic/AuthorizedImage.vue'
import type { components } from '../../api/schema'
import { confirmAction } from '../../app/confirm'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import YSelect from '../../ui/YSelect.vue'
import { checkDinoCacheFirst, dinoBackbones } from '../dinov3'
import { formatNumber, mt, mtOr } from '../zh-CN'
import ProbeJob from './ProbeJob.vue'

type Request = components['schemas']['ApplicabilityRequest']
type SourceType = 'dataset' | 'snapshot' | 'directory'
type LabelFormat = NonNullable<Request['directory_format']>
const store = useModelops()
const workbench = useWorkbench()
const sourceType = ref<SourceType>('dataset')
const sourceId = ref('')
const directory = ref('')
const directoryFormat = ref<LabelFormat | 'unlabelled'>('unlabelled')
const repo = ref(dinoBackbones[0].value)
const score = ref(0.8)
const minimum = ref(20)
const limit = ref(128)
const submitting = ref(false)
const chosenReport = ref('')
const showForm = ref(false)
const sourceTypes = (['dataset', 'snapshot', 'directory'] as const).map((value) => ({
  value,
  label: mt(value),
}))
const formats = computed(() => {
  const task = store.detail?.task.task_type
  const choices: LabelFormat[] =
    task === 'image_classification'
      ? ['image_folder']
      : task === 'semantic_segmentation'
        ? ['mask_folder', 'coco']
        : ['yolo', 'coco', 'mask_folder']
  return (['unlabelled', ...choices] as const).map((value) => ({ value, label: mt(value) }))
})
const records = computed(() =>
  sourceType.value === 'snapshot'
    ? (store.detail?.snapshots ?? [])
    : (store.detail?.datasets ?? []),
)
const sources = computed(() => records.value.map((item) => ({ value: item.id, label: item.name })))
const selectedSource = computed(() =>
  records.value.some((item) => item.id === sourceId.value)
    ? sourceId.value
    : (records.value.at(-1)?.id ?? ''),
)
const reports = computed(() => [...(store.detail?.applicability_checks ?? [])].reverse())
const report = computed(
  () =>
    reports.value.find(
      (item) => item.id === chosenReport.value || item.job_id === chosenReport.value,
    ) ?? reports.value[0],
)
const reportOptions = computed(() =>
  reports.value.map((item) => ({
    value: item.id,
    label: `${mt(item.verdict)} · ${new Date(item.created_at).toLocaleString('zh-CN')}`,
  })),
)
const recommendation = computed(() =>
  report.value?.models.find((item) => item.id === report.value?.recommended_id),
)
const ready = computed(
  () =>
    store.runtime?.state === 'installed' &&
    !!store.detail &&
    (sourceType.value === 'directory' ? !!directory.value : !!selectedSource.value),
)

async function choose() {
  const paths = await window.yzpt.dialogs.open('source-directory')
  if (paths[0]) directory.value = paths[0]
}

async function check() {
  if (!ready.value || !store.detail || submitting.value) return
  const taskId = store.detail.task.id
  const repoId = repo.value
  submitting.value = true
  try {
    const source: Pick<Request, 'directory' | 'directory_format' | 'snapshot_id' | 'dataset_id'> =
      sourceType.value === 'directory'
        ? {
            directory: directory.value,
            directory_format: directoryFormat.value === 'unlabelled' ? null : directoryFormat.value,
          }
        : sourceType.value === 'snapshot'
          ? { snapshot_id: selectedSource.value }
          : { dataset_id: selectedSource.value }
    const request: Omit<Request, 'cached_only'> = {
      task_id: taskId,
      backbone: { repo_id: repoId, imgsz: 224, batch: 4 },
      ...source,
      target_score: score.value,
      minimum_labelled: minimum.value,
      max_images: limit.value,
      device: 'auto',
    }
    const job = await workbench.perform(() =>
      checkDinoCacheFirst(
        (cached_only) => store.checkApplicability({ ...request, cached_only }),
        () => confirmAction(repoId, mt('getDinoBackbone')),
      ),
    )
    if (job) {
      chosenReport.value = job.id
      showForm.value = false
    }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <section class="cv-view">
    <div v-if="report" class="toolbar">
      <YSelect
        :model-value="report.id"
        :options="reportOptions"
        :aria-label="mt('applicability')"
        @update:model-value="(next: string) => (chosenReport = next)"
      />
      <button type="button" class="button small" @click="showForm = !showForm">
        {{ mt(showForm ? 'close' : 'newCheck') }}
      </button>
    </div>
    <div v-if="!report || showForm" class="check-form">
      <el-form label-position="top" class="p4-fields" @submit.prevent="check">
        <el-form-item :label="mt('probeSource')">
          <YSelect v-model="sourceType" :options="sourceTypes" :aria-label="mt('probeSource')" />
        </el-form-item>
        <el-form-item v-if="sourceType === 'directory'" :label="mt('sourceFolder')">
          <button type="button" class="button" :title="directory" @click="choose">
            {{ directory ? directory.split(/[\\/]/).at(-1) : mt('chooseFolder') }}
          </button>
        </el-form-item>
        <el-form-item v-else :label="mt(sourceType)">
          <YSelect
            :model-value="selectedSource"
            :options="sources"
            :aria-label="mt(sourceType)"
            @update:model-value="(next: string) => (sourceId = next)"
          />
        </el-form-item>
        <el-form-item v-if="sourceType === 'directory'" :label="mt('dataFormat')">
          <YSelect v-model="directoryFormat" :options="formats" :aria-label="mt('dataFormat')" />
        </el-form-item>
        <el-form-item :label="mt('baseModel')">
          <YSelect v-model="repo" :options="dinoBackbones" :aria-label="mt('baseModel')" />
        </el-form-item>
        <el-form-item :label="mt('targetScore')">
          <el-input-number v-model="score" :min="0.01" :max="1" :step="0.05" :precision="2" />
        </el-form-item>
        <el-form-item :label="mt('minimumLabelled')">
          <el-input-number v-model="minimum" :min="8" :max="256" />
        </el-form-item>
        <el-form-item :label="mt('maxProbeImages')">
          <el-input-number v-model="limit" :min="1" :max="256" />
        </el-form-item>
      </el-form>
      <div class="toolbar">
        <button type="button" class="button primary" :disabled="!ready || submitting" @click="check">
          {{ mt('checkApplicability') }}
        </button>
      </div>
    </div>
    <ProbeJob operation="applicability" />
    <div v-if="!report" class="empty">{{ mt('noApplicabilityChecks') }}</div>
    <template v-else>
      <div class="probe-summary">
        <strong>{{ mt(report.verdict) }}</strong>
        <span>{{ mtOr(report.reason) }}</span>
        <span v-if="recommendation">{{ mt('recommendedModel') }} · {{ recommendation.name }}</span>
      </div>
      <dl class="probe-facts">
        <div>
          <dt>{{ mt('images') }}</dt>
          <dd>{{ report.image_count }}</dd>
        </div>
        <div>
          <dt>{{ mt('labelledImages') }}</dt>
          <dd>{{ report.labelled_images }}</dd>
        </div>
        <div>
          <dt>{{ mt('lockedImagesExcluded') }}</dt>
          <dd>{{ report.locked_images_excluded }}</dd>
        </div>
        <div v-if="report.independent_images_available != null">
          <dt>{{ mt('commonIndependentImages') }}</dt>
          <dd>{{ report.independent_images_available }}</dd>
        </div>
        <div v-if="report.labelled_images">
          <dt>{{ mt('targetScore') }} · {{ mtOr(report.primary_metric) }}</dt>
          <dd>{{ formatNumber(report.target_score) }}</dd>
        </div>
        <div v-if="report.omitted_library_models">
          <dt>{{ mt('omittedLibraryModels') }}</dt>
          <dd>{{ report.omitted_library_models }}</dd>
        </div>
      </dl>
      <div v-if="report.models.length" class="scroll-table">
        <table class="cv-table">
          <thead>
            <tr>
              <th>{{ mt('modelName') }}</th>
              <th>{{ mt('centroidCosineDistance') }}</th>
              <th>{{ mt('mmd2') }} / {{ mt('mmdThreshold') }}</th>
              <th v-if="report.labelled_images">{{ mtOr(report.primary_metric) }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="item in report.models"
              :key="`${item.source}:${item.id}`"
              :class="{ selected: item.id === report.recommended_id }"
            >
              <td>
                <strong>{{ item.name }}</strong>
                <small v-if="item.distance"
                  >{{ mt('referenceImages') }} · {{ item.distance.reference_images }}</small
                >
                <small v-if="item.overlap_images"
                  >{{ mt('overlapImages') }} · {{ item.overlap_images }}</small
                >
                <small v-for="issue in item.limitations" :key="issue">{{ mtOr(issue) }}</small>
              </td>
              <td class="num">{{ formatNumber(item.distance?.centroid_cosine_distance, 6) }}</td>
              <td class="num">
                {{ formatNumber(item.distance?.mmd2, 6) }} /
                {{ formatNumber(item.distance?.mmd2_p95, 6) }}
                <small v-if="item.distance?.shifted != null">
                  {{ mt(item.distance.shifted ? 'shiftDetected' : 'shiftNotDetected') }}
                </small>
                <small v-if="item.distance_overlap_images">
                  {{ mt('distanceOverlapImages') }} · {{ item.distance_overlap_images }}
                </small>
                <small v-if="!report.labelled_images && item.independent_images_available != null">
                  {{ mt('independentImagesAvailable') }} · {{ item.independent_images_available }}
                </small>
              </td>
              <td v-if="report.labelled_images" class="num">
                {{ formatNumber(item.metrics?.[report.primary_metric] as number | undefined) }}
                <small v-if="item.metrics || item.independent_images_available != null">
                  {{ mt('scoredImages') }} · {{ item.scored_images }}
                </small>
                <small v-if="item.independent_images_available != null">
                  {{ mt('independentImagesAvailable') }} · {{ item.independent_images_available }}
                </small>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <h3>{{ mt('probeExamples') }}</h3>
      <div class="probe-images">
        <figure v-for="item in report.examples" :key="item.image_id">
          <AuthorizedImage
            :src="`/api/v1/cv/applicability/${report.id}/examples/${item.image_id}.jpg`"
            scope="modelops"
            :alt="item.name"
          />
          <figcaption :title="item.name">{{ item.name }}</figcaption>
        </figure>
      </div>
    </template>
  </section>
</template>

<style scoped src="./views.css" />
<style scoped>
.check-form {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.probe-summary,
.probe-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
}
.check-form {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-subtle);
}
.probe-summary,
.probe-facts div {
  background: var(--yz-subtle);
  padding: 8px 12px;
  border-radius: var(--yz-radius);
}
.probe-summary strong {
  color: var(--yz-accent);
}
.probe-facts {
  margin: 0;
}
.probe-facts dt,
small {
  color: var(--yz-muted);
}
.probe-facts dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}
small {
  display: block;
}
.probe-images {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(108px, 1fr));
  gap: 8px;
}
figure {
  margin: 0;
  min-width: 0;
}
figure :deep(img) {
  width: 100%;
  height: 84px;
  object-fit: contain;
  background: var(--yz-subtle);
}
figcaption {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--yz-muted);
}
</style>
