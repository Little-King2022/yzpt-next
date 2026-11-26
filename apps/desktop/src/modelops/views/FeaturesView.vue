<script setup lang="ts">
import { computed, ref } from 'vue'
import { confirmAction } from '../../app/confirm'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import YSelect from '../../ui/YSelect.vue'
import { dinoBackbones, type DinoSelection } from '../dinov3'
import TrainDialog from '../dialogs/TrainDialog.vue'
import { mt } from '../zh-CN'
import ProbeJob from './ProbeJob.vue'

const store = useModelops()
const workbench = useWorkbench()
const selectedSplit = ref('')
const repo = ref(dinoBackbones[0].value)
const size = ref(224)
const patches = ref(true)
const submitting = ref(false)
const trainOpen = ref(false)
const trainSplit = ref('')
const trainingBase = ref<DinoSelection>({
  repo: repo.value,
  imgsz: size.value,
})
const splits = computed(() => store.detail?.splits ?? [])
const options = computed(() => splits.value.map((item) => ({ value: item.id, label: item.name })))
const split = computed(() => selectedSplit.value || splits.value.at(-1)?.id || '')
const supportsHead = computed(() =>
  ['image_classification', 'semantic_segmentation'].includes(store.detail?.task.task_type ?? ''),
)
const ready = computed(
  () => store.runtime?.state === 'installed' && !!split.value && size.value % 16 === 0,
)
const records = computed(() => [...(store.detail?.features ?? [])].reverse())

function train(
  splitId: string,
  model: string,
  imgsz: number,
  revision?: string,
  source?: DinoSelection['source'],
) {
  trainSplit.value = splitId
  trainingBase.value = { repo: model, imgsz, revision, source }
  trainOpen.value = true
}

async function extract() {
  if (!ready.value || submitting.value) return
  submitting.value = true
  try {
    try {
      await confirmAction(repo.value, mt('getDinoBackbone'))
    } catch {
      return
    }
    await workbench.perform(() =>
      store.extractFeatures({
        split_id: split.value,
        backbone: { repo_id: repo.value, imgsz: size.value, batch: 4 },
        patches: patches.value,
        device: 'auto',
      }),
    )
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <section class="cv-view">
    <el-form label-position="top" class="p4-fields" @submit.prevent="extract">
      <el-form-item :label="mt('split')">
        <YSelect
          :model-value="split"
          :options="options"
          :aria-label="mt('split')"
          @update:model-value="(next: string) => (selectedSplit = next)"
        />
      </el-form-item>
      <el-form-item :label="mt('baseModel')">
        <YSelect v-model="repo" :options="dinoBackbones" :aria-label="mt('baseModel')" />
      </el-form-item>
      <el-form-item :label="mt('imgsz')">
        <el-input-number v-model="size" :min="64" :max="2048" :step="16" />
      </el-form-item>
      <el-form-item :label="mt('features')">
        <el-checkbox v-model="patches">{{ mt('patchTokens') }}</el-checkbox>
      </el-form-item>
    </el-form>
    <div class="toolbar">
      <button
        type="button"
        class="button primary"
        :disabled="!ready || submitting"
        @click="extract"
      >
        {{ mt('extractFeatures') }}
      </button>
      <button
        v-if="supportsHead"
        type="button"
        class="button"
        :disabled="!ready"
        @click="train(split, repo, size)"
      >
        {{ mt('startTraining') }}
      </button>
    </div>
    <ProbeJob operation="dinov3_features" />
    <div v-if="!records.length" class="empty">{{ mt('noFeatures') }}</div>
    <div v-else class="scroll-table">
      <table class="cv-table">
        <thead>
          <tr>
            <th>{{ mt('baseModel') }}</th>
            <th>{{ mt('imgsz') }}</th>
            <th>{{ mt('features') }}</th>
            <th>{{ mt('images') }}</th>
            <th>{{ mt('extractedImages') }}</th>
            <th>{{ mt('featureCacheHits') }}</th>
            <th v-if="supportsHead">{{ mt('training') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in records" :key="item.id">
            <td>
              {{
                dinoBackbones.find((model) => model.value === item.base.repo_id)?.label ??
                item.base.repo_id
              }}
              <br /><small class="mono">
                {{
                  mt(
                    item.base.source === 'modelscope'
                      ? 'hubSourceModelScope'
                      : 'hubSourceHuggingFace',
                  )
                }}
                · {{ item.base.revision.slice(0, 12) }}
              </small>
            </td>
            <td>{{ item.base.preprocessing?.size }}</td>
            <td>{{ item.patches ? mt('patchTokens') : mt('clsTokens') }}</td>
            <td class="num">{{ item.image_count }}</td>
            <td class="num">{{ item.extracted }}</td>
            <td class="num">{{ item.cache_hits }}</td>
            <td v-if="supportsHead">
              <button
                type="button"
                class="button small"
                :disabled="
                  !splits.some((row) => row.id === item.split_id) ||
                  store.runtime?.state !== 'installed'
                "
                @click="
                  train(
                    item.split_id,
                    item.base.repo_id,
                    item.base.preprocessing.size,
                    item.base.revision,
                    item.base.source,
                  )
                "
              >
                {{ mt('startTraining') }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <TrainDialog v-model="trainOpen" :splits="splits" :split-id="trainSplit" :dino="trainingBase" />
  </section>
</template>

<style scoped src="./views.css" />
