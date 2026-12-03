<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import Icon from '../app/Icon.vue'
import { confirmAction } from '../app/confirm'
import { useModelops, type WorkshopView } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import DiscoveryView from './views/DiscoveryView.vue'
import DatasetsView from './views/DatasetsView.vue'
import AnnotationsView from './views/AnnotationsView.vue'
import TrainingView from './views/TrainingView.vue'
import EvaluationView from './views/EvaluationView.vue'
import ModelsView from './views/ModelsView.vue'
import ImageStudiesView from './views/ImageStudiesView.vue'
import HubSettingsDialog from './dialogs/HubSettingsDialog.vue'
import TaskSettingsDialog from './dialogs/TaskSettingsDialog.vue'
import { mt, type ModelopsKey } from './zh-CN'

const props = defineProps<{ agentic?: boolean }>()
const emit = defineEmits<{ create: [] }>()
const store = useModelops(),
  workbench = useWorkbench()
const task = computed(() =>
  store.detail?.task.id === store.selectedTaskId ? store.detail.task : store.selectedTask,
)
const detail = computed(() =>
  store.detail?.task.id === store.selectedTaskId ? store.detail : null,
)
type StepState = 'pending' | 'active' | 'done' | 'attention'
const views: { id: WorkshopView; label: ModelopsKey; icon: string; component: unknown }[] = [
  { id: 'overview', label: 'overview', icon: 'target', component: DiscoveryView },
  { id: 'datasets', label: 'dataTab', icon: 'image_multiple', component: DatasetsView },
  { id: 'annotations', label: 'annotationTab', icon: 'edit', component: AnnotationsView },
  { id: 'training', label: 'training', icon: 'data_usage', component: TrainingView },
  {
    id: 'evaluation',
    label: 'evalRegisterTab',
    icon: 'checkmark_circle',
    component: EvaluationView,
  },
]
function stageState(name: string) {
  return task.value?.stages.find((item) => item.stage === name)?.state
}
function stepState(id: WorkshopView): StepState {
  if (id === 'overview') {
    if (stageState('applicability') === 'done' || stageState('search') === 'done') return 'done'
    return 'pending'
  }
  if (id === 'datasets') {
    if (!detail.value) return stageState('annotation') ?? 'pending'
    if (detail.value.splits.length > 0) return 'done'
    if (stageState('annotation') === 'attention') return 'attention'
    if (detail.value.datasets.length > 0) return 'active'
    return 'pending'
  }
  if (id === 'annotations') {
    const ann = stageState('annotation')
    const spec = stageState('annotation_spec')
    if (ann === 'attention') return 'attention'
    if (ann === 'done' || spec === 'done') return 'done'
    if (ann === 'active') return 'active'
    return 'pending'
  }
  if (id === 'training') return stageState('training') ?? 'pending'
  if (id === 'evaluation') {
    if (stageState('registration') === 'done') return 'done'
    if (stageState('evaluation') === 'done') return 'active'
    if ((detail.value?.candidates.length ?? 0) > 0) return 'attention'
    return 'pending'
  }
  return 'pending'
}
function stepCount(id: WorkshopView): number {
  if (!task.value) return 0
  if (id === 'datasets') return detail.value?.datasets.length ?? task.value.counts.cv_dataset ?? 0
  if (id === 'training')
    return detail.value?.training_runs.length ?? task.value.counts.cv_training_run ?? 0
  if (id === 'evaluation')
    return detail.value?.candidates.length ?? task.value.counts.cv_candidate ?? 0
  return 0
}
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
      <span class="workshop-mark">
        <Icon
          :name="store.section === 'models' ? 'cube' : task ? 'layer' : 'brain_circuit'"
          :size="18"
        />
      </span>
      <div class="workshop-identity">
        <h2>
          {{
            store.section === 'image-studies'
              ? mt('imageStudies')
              : store.section === 'models'
                ? mt('models')
                : task?.name || mt('title')
          }}
        </h2>
        <div v-if="store.section === 'tasks' && task" class="task-tags">
          <span class="status-tag task-type">{{ mt(task.task_type as ModelopsKey) }}</span>
          <span v-for="name in task.classes.slice(0, 8)" :key="name" class="class-name">{{
            name
          }}</span>
        </div>
        <div v-else-if="store.section === 'models'" class="task-tags">
          <span class="class-name">{{ store.models.length }} {{ mt('models') }}</span>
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
        v-if="store.section === 'tasks' && task"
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
      <button
        v-if="props.agentic"
        type="button"
        class="layout-toggle"
        :class="store.layout === 'workspace' ? 'button small active' : 'agent-icon-button'"
        :aria-label="mt(store.layout === 'workspace' ? 'restoreSplit' : 'expandWorkspace')"
        :title="mt(store.layout === 'workspace' ? 'restoreSplit' : 'expandWorkspace')"
        @click="store.layout = store.layout === 'workspace' ? 'split' : 'workspace'"
      >
        <Icon
          :name="store.layout === 'workspace' ? 'arrow_minimize' : 'arrow_maximize'"
          :size="15"
        />
        <span v-if="store.layout === 'workspace'">{{ mt('restoreSplit') }}</span>
      </button>
    </header>
    <div v-if="store.section === 'image-studies'" class="study-workspace">
      <ImageStudiesView />
    </div>
    <div v-else-if="store.section === 'models'" class="models-scroll">
      <ModelsView />
    </div>
    <template v-else-if="task">
      <TabsRoot :model-value="store.view" class="workshop-views" @update:model-value="selectView">
        <TabsList class="view-tabs" :aria-label="mt('workspace')">
          <TabsTrigger
            v-for="item in views"
            :key="item.id"
            :value="item.id"
            :data-stage-state="stepState(item.id)"
          >
            <span class="step-dot" :class="stepState(item.id)" />
            <Icon :name="item.icon" :size="15" />
            <span>{{ mt(item.label) }}</span>
            <span v-if="stepCount(item.id)" class="tab-count">{{ stepCount(item.id) }}</span>
          </TabsTrigger>
          <span class="workflow-wip" data-wip="monitoring">
            <span>{{ mt('monitoring') }}</span>
            <span class="status-tag">{{ mt('wip') }}</span>
          </span>
        </TabsList>
        <TabsContent
          v-for="item in views"
          :key="item.id"
          v-show="store.view === item.id"
          :value="item.id"
          :force-mount="item.id === 'annotations'"
          class="view-scroll"
        >
          <component
            :is="item.component"
            :key="task.id"
            v-bind="
              item.id === 'overview' || item.id === 'datasets' ? { agentic: props.agentic } : {}
            "
          />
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
  grid-template-rows: auto minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  height: 100%;
  background: var(--yz-panel);
}
.workshop-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 18px;
  background: var(--yz-subtle);
  border-bottom: 1px solid var(--yz-border);
  flex-wrap: wrap;
}
.workshop-head :deep(.button.small) {
  height: 30px;
  padding: 0 12px;
  font-size: 12.5px;
  border-radius: 7px;
  gap: 6px;
}
.workshop-head :deep(.agent-icon-button) {
  width: 32px;
  height: 32px;
  border-radius: 8px;
}
.workshop-mark {
  display: grid;
  place-items: center;
  flex: none;
  width: 38px;
  height: 38px;
  border-radius: 10px;
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.workshop-identity {
  display: grid;
  flex: 1 1 120px;
  min-width: 0;
  gap: 3px;
}
h2 {
  margin: 0;
  font-size: 17px;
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
.layout-toggle.active {
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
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
  align-items: center;
  gap: 4px;
  padding: 0 14px;
  border-bottom: 1px solid var(--yz-border);
  background: var(--yz-subtle);
  overflow-x: auto;
  scrollbar-width: none;
}
.view-tabs::-webkit-scrollbar {
  display: none;
}
.view-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 42px;
  padding: 0 10px;
  border: 0;
  border-bottom: 2.5px solid transparent;
  background: transparent;
  color: var(--yz-muted);
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background 140ms var(--yz-ease),
    color 140ms var(--yz-ease),
    border-color 140ms var(--yz-ease);
}
.view-tabs button:hover {
  background: var(--yz-hover);
}
.view-tabs button[data-state='active'] {
  color: var(--yz-accent);
  border-bottom-color: var(--yz-accent);
  font-weight: 500;
}
.step-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--yz-border-strong);
  flex: none;
}
.step-dot.done {
  background: var(--yz-accent);
}
.step-dot.active {
  background: var(--yz-info);
}
.step-dot.attention {
  background: var(--yz-warning);
}
.tab-count {
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
  color: var(--yz-faint);
}
.workflow-wip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-left: auto;
  padding: 0 6px;
  color: var(--yz-faint);
  font-size: var(--yz-fs-xs);
  white-space: nowrap;
}
.view-scroll,
.models-scroll {
  min-height: 0;
  overflow: auto;
}
.study-workspace {
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}
.workshop-empty {
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 10px;
  color: var(--yz-muted);
}
</style>
