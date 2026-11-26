<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, unwrap } from '../api/client'
import Icon from '../app/Icon.vue'
import type { CvTask } from '../stores/modelops'
import { useAgentic } from '../agentic/workspace'
import { mt, type ModelopsKey } from './zh-CN'

/** Conversation card of a workshop modelling task, read live from the workshop (D-70). */
const props = defineProps<{ taskId: string; label: string }>()
const task = ref<CvTask | null>(null),
  missing = ref(false)
const progress = computed(() => task.value ? Math.round(task.value.stages.filter((item) => item.state === 'done').length / task.value.stages.length * 100) : 0)
const current = computed(() => task.value?.stages.find((item) => item.state === 'active' || item.state === 'attention') ?? task.value?.stages.find((item) => item.state === 'pending'))
onMounted(async () => {
  try {
    task.value = unwrap(
      await api().GET('/api/v1/cv/tasks/{task_id}', { params: { path: { task_id: props.taskId } } }),
    ).task
  } catch {
    missing.value = true
  }
})
</script>

<template>
  <div class="ou-modelops-task">
    <header>
      <Icon name="brain_circuit" :size="16" />
      <strong>{{ task?.name ?? label }}</strong>
      <span v-if="task" class="status-tag">{{ mt(task.task_type as ModelopsKey) }}</span>
    </header>
    <ol v-if="task" class="stages">
      <li v-for="item in task.stages" :key="item.stage" :class="item.state">
        {{ mt(item.stage as ModelopsKey) }}
      </li>
    </ol>
    <div v-if="task" class="summary">
      <progress :value="progress" max="100" />
      <span>{{ progress }}%</span>
      <span v-if="current">{{ mt(current.stage as ModelopsKey) }}</span>
      <span>{{ task.counts.cv_candidate ?? 0 }} {{ mt('candidates') }}</span>
    </div>
    <button type="button" class="button small" :disabled="missing" @click="useAgentic().openEntity('cv_task', taskId)">
      {{ mt('openWorkshop') }}
    </button>
  </div>
</template>

<style scoped>
.ou-modelops-task {
  display: grid;
  gap: 8px;
  justify-items: start;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
}
header {
  display: flex;
  align-items: center;
  gap: 6px;
}
.stages {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: var(--yz-fs-xs);
}
.stages li {
  padding: 1px 6px;
  border-radius: var(--yz-radius-sm);
  background: var(--yz-hover);
  color: var(--yz-muted);
}
.stages li.done {
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.stages li.active {
  background: var(--yz-info-soft);
  color: var(--yz-info);
}
.stages li.attention {
  background: var(--yz-warning-soft);
  color: var(--yz-warning);
}
.summary { display: flex; align-items: center; gap: 7px; color: var(--yz-muted); font-size: var(--yz-fs-xs); }
.summary progress { width: 90px; }
</style>
