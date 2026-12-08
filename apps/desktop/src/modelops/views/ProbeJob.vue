<script setup lang="ts">
import { computed } from 'vue'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt } from '../zh-CN'
import CvJobDetails from '../CvJobDetails.vue'

const props = defineProps<{ operation: 'dinov3_features' | 'applicability' }>()
const store = useModelops()
const workbench = useWorkbench()
const job = computed(
  () =>
    store.jobs
      .filter((item) => {
        const params = item.params as Record<string, unknown> | undefined
        return params?.op === props.operation && params.task_id === store.selectedTaskId
      })
      .sort((left, right) => right.created_at.localeCompare(left.created_at))[0],
)
const active = computed(() => job.value?.state === 'queued' || job.value?.state === 'running')
</script>

<template>
  <div v-if="job && job.state !== 'succeeded'" class="job-line" aria-live="polite">
    <span class="title">{{ job.error_code === 'hub_gated' ? mt('hub_gated') : job.message }}</span>
    <progress v-if="active" :value="job.progress" max="1" :aria-label="mt('progress')" />
    <button
      v-if="active"
      type="button"
      class="button small"
      @click="workbench.perform(() => store.cancelJob(job!.id))"
    >
      {{ mt('cancel') }}
    </button>
    <CvJobDetails v-if="job.state === 'failed'" :key="job.id" :job="job" />
  </div>
</template>

<style scoped src="./views.css" />
<style scoped>
.job-line { flex-wrap: wrap; }
</style>
