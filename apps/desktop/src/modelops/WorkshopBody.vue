<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../app/Icon.vue'
import { confirmAction } from '../app/confirm'
import { useModelops, type WorkshopView } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import StageBoard from './StageBoard.vue'
import DiscoveryView from './views/DiscoveryView.vue'
import DatasetsView from './views/DatasetsView.vue'
import TrainingView from './views/TrainingView.vue'
import EvaluationView from './views/EvaluationView.vue'
import ModelsView from './views/ModelsView.vue'
import HubSettingsDialog from './dialogs/HubSettingsDialog.vue'
import TaskSettingsDialog from './dialogs/TaskSettingsDialog.vue'
import { mt, type ModelopsKey } from './zh-CN'

const emit = defineEmits<{ create: [] }>()
const store = useModelops(),
  workbench = useWorkbench()
const task = computed(() => store.detail?.task ?? store.selectedTask)
const views: { id: WorkshopView; label: ModelopsKey; icon: string }[] = [
  { id: 'discovery', label: 'discovery', icon: 'target' },
  { id: 'datasets', label: 'datasets', icon: 'image_multiple' },
  { id: 'training', label: 'training', icon: 'data_usage' },
  { id: 'evaluation', label: 'evaluation', icon: 'checkmark_circle' },
  { id: 'models', label: 'models', icon: 'cube' },
]
const runtime = computed(() => store.runtime)
const hubOpen = ref(false)
const taskSettingsOpen = ref(false)
const installing = computed(() =>
  store.activeJobs.find((job) => (job.params as Record<string, unknown>)?.op === 'runtime_install'),
)
const runtimeLabel = computed(() => {
  const value = runtime.value
  if (!value) return ''
  if (value.state === 'missing') return mt('runtimeMissing')
  if (value.state === 'broken') return mt('runtimeBroken')
  return value.outdated ? mt('runtimeOutdated') : (value.devices?.[0]?.name ?? mt('cpuOnly'))
})
async function install() {
  try {
    await confirmAction(`${mt('runtime')} · PyTorch · Ultralytics`, mt('installRuntime'))
  } catch {
    return
  }
  const job = await workbench.perform(store.installRuntime)
  if (job) ElMessage.success(mt('installSubmitted'))
}
</script>

<template>
  <section class="workshop-body">
    <header class="workshop-head">
      <template v-if="task">
        <h2>{{ task.name }}</h2>
        <span class="status-tag">{{ mt(task.task_type as ModelopsKey) }}</span>
        <span v-for="name in task.classes.slice(0, 8)" :key="name" class="status-tag">{{ name }}</span>
      </template>
      <span v-else class="title">{{ mt('title') }}</span>
      <span class="spacer" />
      <span
        v-if="runtime"
        class="runtime"
        :class="runtime.state"
        :title="runtime.torch ? `torch ${runtime.torch} · ultralytics ${runtime.ultralytics}` : mt('runtime')"
      >
        <Icon :name="runtime.state === 'installed' ? 'flash' : 'warning'" :size="14" />
        {{ mt('runtime') }} · {{ runtimeLabel }}
      </span>
      <button
        v-if="task"
        type="button"
        class="agent-icon-button"
        :aria-label="mt('editTask')"
        :title="mt('editTask')"
        @click="taskSettingsOpen = true"
      >
        <Icon name="edit" :size="16" />
      </button>
      <button
        v-if="runtime && (runtime.state !== 'installed' || runtime.outdated)"
        type="button"
        class="button small"
        :disabled="!!installing || !runtime.spec_available"
        @click="install"
      >
        <Icon name="arrow_download" :size="14" />{{ mt('install') }}
      </button>
      <progress v-if="installing" :value="installing.progress" max="1" class="install-progress" />
      <button
        type="button"
        class="agent-icon-button"
        :class="{ unset: store.hub && !store.hub.token_configured }"
        :aria-label="mt('hub')"
        :title="mt('hub')"
        @click="hubOpen = true"
      >
        <Icon name="globe" :size="16" />
      </button>
      <slot name="actions" />
    </header>
    <template v-if="task">
      <StageBoard :task="task" class="stages" @open="(view) => (store.view = view)" />
      <nav class="view-tabs" role="tablist">
        <button
          v-for="item in views"
          :key="item.id"
          type="button"
          role="tab"
          :aria-selected="store.view === item.id"
          :class="{ active: store.view === item.id }"
          @click="store.view = item.id"
        >
          <Icon :name="item.icon" :size="15" />{{ mt(item.label) }}
        </button>
      </nav>
      <div class="view-scroll">
        <DiscoveryView v-if="store.view === 'discovery'" />
        <DatasetsView v-else-if="store.view === 'datasets'" />
        <TrainingView v-else-if="store.view === 'training'" />
        <EvaluationView v-else-if="store.view === 'evaluation'" />
        <ModelsView v-else />
      </div>
    </template>
    <div v-else-if="store.loaded" class="workshop-empty">
      <Icon name="brain_circuit" :size="32" />
      <strong>{{ mt('noTasks') }}</strong>
      <button type="button" class="button primary" @click="emit('create')">{{ mt('newTask') }}</button>
    </div>
    <HubSettingsDialog v-model="hubOpen" />
    <TaskSettingsDialog v-model="taskSettingsOpen" />
  </section>
</template>

<style scoped>
.workshop-body {
  display: grid;
  grid-template-rows: auto auto auto 1fr;
  min-width: 0;
  min-height: 0;
  height: 100%;
  background: var(--yz-panel);
}
.workshop-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 48px;
  padding: 8px 16px;
  border-bottom: 1px solid var(--yz-border);
  flex-wrap: wrap;
}
h2 {
  margin: 0;
  font-size: var(--yz-fs-lg);
  font-weight: 600;
}
.title {
  font-weight: 600;
}
.spacer {
  flex: 1;
}
.runtime {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.runtime.missing,
.runtime.broken {
  color: var(--yz-warning);
}
.install-progress {
  width: 90px;
}
.stages {
  padding: 10px 16px 0;
}
.view-tabs {
  display: flex;
  gap: 2px;
  padding: 10px 16px 0;
  border-bottom: 1px solid var(--yz-border);
}
.view-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--yz-muted);
  cursor: pointer;
}
.view-tabs button.active {
  color: var(--yz-text);
  border-bottom-color: var(--yz-accent);
}
.view-scroll {
  min-height: 0;
  overflow: auto;
}
.workshop-empty {
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 10px;
  color: var(--yz-muted);
  grid-row: 2 / -1;
}
</style>
