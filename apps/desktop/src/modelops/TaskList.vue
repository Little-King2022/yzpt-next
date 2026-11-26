<script setup lang="ts">
import { computed } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../app/Icon.vue'
import { confirmAction } from '../app/confirm'
import { showContextMenu, type MenuEntry } from '../app/contextMenu'
import { useModelops, type CvTask } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import { mt, type ModelopsKey } from './zh-CN'

const props = defineProps<{ compact?: boolean }>()
const emit = defineEmits<{ select: [task: CvTask]; create: [] }>()
const store = useModelops(),
  workbench = useWorkbench()
const ICONS: Record<string, string> = {
  object_detection: 'target',
  instance_segmentation: 'shapes',
  image_classification: 'tag',
  semantic_segmentation: 'layer',
}
const progress = (task: CvTask) => task.stages.filter((item) => item.state === 'done').length
const running = (task: CvTask) => task.stages.some((item) => item.state === 'active')
const tasks = computed(() => store.tasks)
const addable = computed(() =>
  store.examples.filter(
    (item) => item.state === 'available' || item.state === 'dismissed' || item.state === 'failed',
  ),
)
const isExample = (task: CvTask) => Boolean((task.origin as Record<string, unknown>)?.example)
async function remove(task: CvTask) {
  try {
    await confirmAction(`${mt('deleteTask')}「${task.name}」？`, '', {
      confirmButtonText: mt('remove'),
      cancelButtonText: mt('cancel'),
      type: 'warning',
      danger: true,
    })
  } catch {
    return
  }
  const done = await workbench.perform(async () => {
    await store.deleteTask(task.id)
    return true
  })
  if (done) ElMessage.success(`${mt('taskDeleted')}：${task.name}`)
}
async function archive(task: CvTask) {
  await workbench.perform(() => store.patchTask(task.id, { status: 'archived' }))
}
async function addExamples() {
  for (const item of addable.value) {
    const job = await workbench.perform(() => store.installExample(item.id))
    if (job) ElMessage.success(`${mt('exampleSubmitted')}：${item.name}`)
  }
}
function taskMenu(event: MouseEvent, task: CvTask) {
  const items: MenuEntry[] = [
    { label: mt('openTask'), icon: 'open', shortcut: 'Enter', run: () => emit('select', task) },
    { label: mt('archiveTask'), icon: 'archive', divided: true, run: () => archive(task) },
    {
      label: mt('deleteTask'),
      icon: 'delete',
      shortcut: 'Delete',
      danger: true,
      divided: true,
      run: () => remove(task),
    },
  ]
  showContextMenu(event, items, task.name)
}
function taskKeys(event: KeyboardEvent, task: CvTask) {
  if (event.key === 'Delete') {
    event.preventDefault()
    void remove(task)
  } else if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
    event.preventDefault()
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
    taskMenu(new MouseEvent('contextmenu', { clientX: rect.left + 20, clientY: rect.bottom }), task)
  }
}
</script>

<template>
  <section class="cv-task-list" :class="{ compact: props.compact }">
    <header>
      <span>{{ mt('tasks') }}</span>
      <span v-if="store.loaded" class="count">{{ tasks.length }}</span>
      <button
        v-if="addable.length"
        type="button"
        class="agent-icon-button small add-example"
        :aria-label="mt('addExample')"
        :title="mt('addExample')"
        @click="addExamples"
      >
        <Icon name="sparkle" :size="14" />
      </button>
      <button
        type="button"
        class="agent-icon-button small"
        :aria-label="mt('newTask')"
        :title="mt('newTask')"
        @click="emit('create')"
      >
        <Icon name="add" :size="15" />
      </button>
    </header>
    <div v-if="store.loaded && !tasks.length" class="empty">
      <Icon name="brain_circuit" :size="22" />
      <span>{{ mt('noTasks') }}</span>
      <button type="button" class="button small primary" @click="emit('create')">
        {{ mt('newTask') }}
      </button>
    </div>
    <div
      v-for="task in tasks"
      :key="task.id"
      class="task-entry"
      :class="{ active: task.id === store.selectedTaskId }"
      @contextmenu="taskMenu($event, task)"
    >
      <button
        type="button"
        class="task-row"
        :data-task="task.id"
        @click="emit('select', task)"
        @keydown="taskKeys($event, task)"
      >
        <Icon :name="ICONS[task.task_type] ?? 'cube'" :size="16" />
        <span class="name">{{ task.name }}</span>
        <span v-if="isExample(task)" class="status-tag">{{ mt('example') }}</span>
        <Icon v-if="running(task)" name="arrow_sync" :size="13" class="spin" />
        <span class="meta" :title="mt(task.task_type as ModelopsKey)"
          >{{ progress(task) }}/{{ task.stages.length }}</span
        >
      </button>
      <button
        type="button"
        class="agent-icon-button small task-archive"
        :aria-label="`${mt('archiveTask')} ${task.name}`"
        :title="mt('archiveTask')"
        @click="archive(task)"
      >
        <Icon name="archive" :size="13" />
      </button>
      <button
        type="button"
        class="agent-icon-button small task-delete"
        :aria-label="`${mt('deleteTask')} ${task.name}`"
        :title="mt('deleteTask')"
        @click="remove(task)"
      >
        <Icon name="delete" :size="13" />
      </button>
    </div>
  </section>
</template>

<style scoped>
.cv-task-list {
  display: grid;
  align-content: start;
  gap: 2px;
}
header {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  font-weight: 600;
}
header .count {
  color: var(--yz-faint);
}
header button:first-of-type {
  margin-left: auto;
}
.task-entry {
  display: flex;
  align-items: center;
  border-radius: var(--yz-radius);
}
.task-entry:hover {
  background: var(--yz-hover);
}
.task-entry.active {
  background: var(--yz-selected);
}
.task-delete {
  flex: none;
  margin-right: 4px;
  opacity: 0;
}
.task-archive {
  flex: none;
  opacity: 0;
}
.task-entry:hover .task-archive,
.task-entry:focus-within .task-archive {
  opacity: 1;
}
.task-entry:hover .task-delete,
.task-delete:focus-visible {
  opacity: 1;
}
.cv-task-list .task-row {
  display: flex;
  flex-direction: row;
  justify-content: flex-start;
  flex: 1;
  min-width: 0;
  align-items: center;
  gap: 8px;
  min-height: 32px;
  padding: 0 8px;
  border: 0;
  border-radius: var(--yz-radius);
  background: transparent;
  color: var(--yz-text);
  font-size: var(--yz-fs-sm);
  text-align: left;
  cursor: pointer;
}

.name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.meta {
  color: var(--yz-faint);
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
}
.empty {
  display: grid;
  justify-items: center;
  gap: 8px;
  padding: 18px 8px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-sm);
}
.spin {
  animation: spin 1.2s linear infinite;
  color: var(--yz-info);
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
