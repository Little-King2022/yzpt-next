<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { useModelops } from '../stores/modelops'
import type { ImageStudy } from './imageStudyPresentation'
import { studyFileLabel } from './imageStudyPresentation'
import { mt } from './zh-CN'

const props = defineProps<{ study: ImageStudy }>()
const store = useModelops(),
  workbench = useWorkbench(),
  busy = ref(false)
const name = ref(''),
  script = ref(''),
  input = ref('')
const csvs = computed(() => (props.study.files ?? []).filter((f) => f.endsWith('.csv')))
watch(
  () => props.study.id,
  () => {
    input.value = csvs.value.find((f) => f.endsWith('/phenotypes.csv')) ?? csvs.value[0] ?? ''
    name.value = ''
    script.value = ''
  },
  { immediate: true },
)
async function submit() {
  busy.value = true
  try {
    await workbench.perform(async () => {
      store.jobs.unshift(
        unwrap(
          await api().POST('/api/v1/cv/image-studies/{study_id}:script', {
            params: { path: { study_id: props.study.id } },
            body: {
              name: name.value,
              input_file: input.value,
              script: script.value,
              timeout_seconds: 300,
            },
            headers: { 'Idempotency-Key': crypto.randomUUID() },
          }),
        ),
      )
    })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <details class="research-script">
    <summary>{{ mt('studyScript') }}</summary>
    <form @submit.prevent="submit">
      <label>{{ mt('studyName') }}<input v-model="name" required /></label>
      <label
        >{{ mt('studyInputCsv')
        }}<select v-model="input" required>
          <option v-for="file in csvs" :key="file" :value="file">{{ studyFileLabel(file) }}</option>
        </select></label
      >
      <label class="wide"
        >{{ mt('studyPython') }}<textarea v-model="script" required spellcheck="false" rows="12" />
      </label>
      <button class="button" :disabled="busy || !input">{{ mt('studyRunScript') }}</button>
    </form>
  </details>
</template>

<style scoped>
.research-script {
  padding: 12px;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
}
summary {
  cursor: pointer;
  font-size: var(--yz-fs-sm);
}
form {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin-top: 12px;
}
label {
  display: grid;
  gap: 5px;
  font-size: var(--yz-fs-sm);
}
input,
select,
textarea {
  min-width: 0;
  padding: 8px;
  color: var(--yz-text);
  background: var(--yz-panel);
  border: 1px solid var(--yz-border);
  border-radius: 5px;
}
.wide {
  grid-column: 1 / -1;
}
textarea {
  font-family: monospace;
  resize: vertical;
}
</style>
