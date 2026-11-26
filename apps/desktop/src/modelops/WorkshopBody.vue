<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import Icon from '../app/Icon.vue'
import { confirmAction } from '../app/confirm'
import { useModelops } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import StageBoard from './StageBoard.vue'
import DiscoveryView from './views/DiscoveryView.vue'
import ApplicabilityView from './views/ApplicabilityView.vue'
import DatasetsView from './views/DatasetsView.vue'
import FeaturesView from './views/FeaturesView.vue'

import AnnotationsView from './views/AnnotationsView.vue'
import TrainingView from './views/TrainingView.vue'
import EvaluationView from './views/EvaluationView.vue'
import ModelsView from './views/ModelsView.vue'
import HubSettingsDialog from './dialogs/HubSettingsDialog.vue'
import TaskSettingsDialog from './dialogs/TaskSettingsDialog.vue'
import { mt, type ModelopsKey } from './zh-CN'

const emit = defineEmits<{ create: [] }>()
const store = useModelops(),
  workbench = useWorkbench()
const task = computed(() =>
  store.detail?.task.id === store.selectedTaskId ? store.detail.task : store.selectedTask,
)
const views = [
  { id: 'discovery', icon: 'target', component: DiscoveryView },
  { id: 'applicability', icon: 'target', component: ApplicabilityView },
  { id: 'datasets', icon: 'image_multiple', component: DatasetsView },
  { id: 'features', icon: 'layer', component: FeaturesView },

  { id: 'annotations', icon: 'edit', component: AnnotationsView },
  { id: 'training', icon: 'data_usage', component: TrainingView },
  { id: 'evaluation', icon: 'checkmark_circle', component: EvaluationView },
  { id: 'models', icon: 'cube', component: ModelsView },
] as const
function selectView(value: string | number) {
  const view = views.find((item) => item.id === value)
  if (view) store.view = view.id
}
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
      <span class="workshop-mark"
        ><Icon :name="task ? 'layer' : 'brain_circuit'" :size="18"
      /></span>
      <div class="workshop-identity">
        <h2>{{ task?.name || mt('title') }}</h2>
        <div v-if="task" class="task-tags">
          <span class="status-tag task-type">{{ mt(task.task_type as ModelopsKey) }}</span>
          <span v-for="name in task.classes.slice(0, 8)" :key="name" class="class-name">{{
            name
          }}</span>
        </div>
      </div>
      <span
        v-if="runtime"
        class="runtime"
        :class="runtime.state"
        :title="
          [
            mt('runtime'),
            runtimeLabel,
            runtime.torch && `PyTorch ${runtime.torch}`,
            runtime.ultralytics && `Ultralytics ${runtime.ultralytics}`,
          ]
            .filter(Boolean)
            .join(' · ')
        "
      >
        <Icon :name="runtime.state === 'installed' ? 'flash' : 'warning'" :size="14" />
        <span>{{ runtimeLabel }}</span>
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
    </header>
    <template v-if="task">
      <StageBoard :task="task" class="stages" @open="(view) => (store.view = view)" />
      <TabsRoot :model-value="store.view" class="workshop-views" @update:model-value="selectView">
        <TabsList class="view-tabs" :aria-label="mt('workspace')">
          <TabsTrigger v-for="item in views" :key="item.id" :value="item.id">
            <Icon :name="item.icon" :size="15" />{{ mt(item.id) }}
          </TabsTrigger>
        </TabsList>
        <TabsContent v-for="item in views" :key="item.id" v-show="store.view === item.id"
          :value="item.id" :force-mount="item.id === 'annotations'" class="view-scroll">
          <component :is="item.component" :key="task.id" />
        </TabsContent>
      </TabsRoot>
    </template>
    <div v-else-if="store.loaded" class="workshop-empty">
      <Icon name="brain_circuit" :size="32" />
      <strong>{{ mt('noTasks') }}</strong>
      <button type="button" class="button primary" @click="emit('create')">
        {{ mt('newTask') }}
      </button>
    </div>
    <HubSettingsDialog v-model="hubOpen" />
    <TaskSettingsDialog v-model="taskSettingsOpen" />
  </section>
</template>

<style scoped>
.workshop-body {
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  height: 100%;
  background: var(--yz-panel);
}
.workshop-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 14px;
  background: var(--yz-subtle);
  flex-wrap: wrap;
}
.workshop-mark {
  display: grid;
  place-items: center;
  flex: none;
  width: 34px;
  height: 34px;
  border-radius: var(--yz-radius);
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.workshop-identity {
  display: grid;
  flex: 1 1 120px;
  min-width: 0;
  gap: 4px;
}
h2 {
  margin: 0;
  font-size: var(--yz-fs-lg);
  font-weight: 600;
  overflow-wrap: anywhere;
}
.task-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 7px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.task-type {
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.class-name {
  min-width: 0;
  overflow-wrap: anywhere;
}
.runtime {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: min(180px, 100%);
  padding: 4px 7px;
  border: 1px solid var(--yz-border);
  border-radius: 999px;
  background: var(--yz-panel);
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
}
.runtime span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.runtime.missing,
.runtime.broken {
  color: var(--yz-warning);
}
.install-progress {
  width: 90px;
}
.stages {
  padding: 0 14px 10px;
  background: var(--yz-subtle);
}
.workshop-views {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  container-type: inline-size;
}
.view-tabs {
  display: flex;
  gap: 2px;
  padding: 0 14px;
  border-bottom: 1px solid var(--yz-border);
  overflow-x: auto;
}
.view-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 12px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--yz-muted);
  white-space: nowrap;
  cursor: pointer;
}
.view-tabs button:hover {
  background: var(--yz-hover);
}
.view-tabs button[data-state='active'] {
  color: var(--yz-accent);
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
