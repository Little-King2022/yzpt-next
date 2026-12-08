<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { t } from '../app/i18n'
import { useWorkbench } from '../stores/workbench'
import type { CvJob } from '../stores/modelops'

const props = defineProps<{ job: CvJob }>()
const workbench = useWorkbench()
const copied = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
const detail = computed(() => props.job.error_detail || props.job.message)
const text = computed(() => [props.job.title, props.job.id, props.job.error_code, detail.value]
  .filter(Boolean).join('\n'))
async function copy() {
  await navigator.clipboard.writeText(text.value)
  copied.value = true
  clearTimeout(timer)
  timer = setTimeout(() => { copied.value = false }, 1500)
}
onBeforeUnmount(() => clearTimeout(timer))
const time = (value: string) => new Date(value).toLocaleString('zh-CN')
</script>

<template>
  <details class="cv-job-details" :data-job-details="job.id">
    <summary>{{ t('details') }}</summary>
    <div class="detail-body">
      <header>
        <code>{{ job.id }}</code>
        <span v-if="job.error_code" class="status-tag failed">{{ job.error_code }}</span>
        <button type="button" class="button small" @click="workbench.perform(copy)">{{ t(copied ? 'copied' : 'copy') }}</button>
      </header>
      <div class="detail-times muted">
        <span>{{ t('createdAt') }} {{ time(job.created_at) }}</span>
        <span v-if="job.finished_at">{{ t('finishedAt') }} {{ time(job.finished_at) }}</span>
      </div>
      <pre v-if="job.error_detail">{{ job.error_detail }}</pre>
    </div>
  </details>
</template>

<style scoped>
.cv-job-details { flex: 1 0 100%; min-width: 0; }
summary { width: fit-content; color: var(--yz-accent); cursor: pointer; padding-block: 4px; }
.detail-body { padding: 10px 12px; border: 1px solid var(--yz-border); border-radius: 8px; background: var(--yz-panel); }
header, .detail-times { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
header code { overflow-wrap: anywhere; }
header button { margin-left: auto; }
.detail-times { margin-top: 8px; font-size: 12px; }
pre { margin: 10px 0 0; max-height: 240px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; }
</style>
