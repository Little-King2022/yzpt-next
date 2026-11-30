<script setup lang="ts">
import { computed } from 'vue'
import { ElMessage } from 'element-plus'
import Icon from '../app/Icon.vue'
import { confirmAction } from '../app/confirm'
import { showContextMenu, type MenuEntry } from '../app/contextMenu'
import { useModelops, type CvTask } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import { taskStatusBadge } from './metrics'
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
const badge = (task: CvTask) => taskStatusBadge(task)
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
async function restore(task: CvTask) {
  const restored = await workbench.perform(() => store.restoreTask(task.id))
  if (restored) ElMessage.success(`${mt('taskRestored')}：${task.name}`)
}
const archived = computed(() => store.archivedTasks)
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
      :class="{ active: store.section === 'tasks' && task.id === store.selectedTaskId }"
      @contextmenu="taskMenu($event, task)"
    >
      <button
        type="button"
        class="task-row"
        :data-task="task.id"
        @click="emit('select', task)"
        @keydown="taskKeys($event, task)"
      >
        <Icon :name="ICONS[task.task_type] ?? 'cube'" :size="15" />
        <span class="name" :title="task.name">{{ task.name }}</span>
        <span v-if="isExample(task)" class="example-tag">{{ mt('example') }}</span>
        <Icon v-if="badge(task).spinning" name="arrow_sync" :size="13" class="spin" />
        <span class="meta-badge" :class="badge(task).tone" :title="mt(task.task_type as ModelopsKey)">{{
          mt(badge(task).label)
        }}</span>
      </button>
      <span class="task-hover-actions">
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
      </span>
    </div>
    <details v-if="archived.length" class="archived-group">
      <summary>
        <Icon name="chevron_right" :size="12" class="caret" />
        <span>{{ mt('archivedTasks') }}</span>
        <span class="count">{{ archived.length }}</span>
      </summary>
      <div
        v-for="task in archived"
        :key="task.id"
        class="archived-entry"
        :data-archived-task="task.id"
      >
        <span class="task-row">
          <Icon :name="ICONS[task.task_type] ?? 'cube'" :size="15" />
          <span class="name" :title="task.name">{{ task.name }}</span>
        </span>
        <span class="task-hover-actions">
          <button
            type="button"
            class="agent-icon-button small task-restore"
            :aria-label="`${mt('restoreTask')} ${task.name}`"
            :title="mt('restoreTask')"
            @click="restore(task)"
          >
            <Icon name="arrow_undo" :size="13" />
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
        </span>
      </div>
    </details>
  </section>
</template>

<style scoped>
.cv-task-list {
  display: grid;
  align-content: start;
  gap: 2px;
  min-width: 0;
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
.task-entry,
.archived-entry {
  position: relative;
  display: flex;
  align-items: center;
  min-width: 0;
  border-radius: var(--yz-radius);
  transition: background 140ms var(--yz-ease);
}
.task-entry:hover,
.archived-entry:hover {
  background: var(--yz-hover);
}
.task-entry.active {
  background: var(--yz-selected);
}
.task-hover-actions {
  position: absolute;
  right: 3px;
  top: 50%;
  transform: translateY(-50%);
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding-left: 10px;
  border-radius: var(--yz-radius);
  background: linear-gradient(90deg, transparent, var(--yz-hover) 28%);
  opacity: 0;
  pointer-events: none;
  transition: opacity 120ms var(--yz-ease);
}
.task-entry.active .task-hover-actions {
  background: linear-gradient(90deg, transparent, var(--yz-selected) 28%);
}
.task-entry:hover .task-hover-actions,
.task-entry:focus-within .task-hover-actions,
.archived-entry:hover .task-hover-actions,
.archived-entry:focus-within .task-hover-actions {
  opacity: 1;
  pointer-events: auto;
}
.cv-task-list .task-row {
  display: flex;
  flex-direction: row;
  justify-content: flex-start;
  flex: 1;
  min-width: 0;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 0 6px;
  border: 0;
  border-radius: var(--yz-radius);
  background: transparent;
  color: var(--yz-text);
  font-size: var(--yz-fs-sm);
  text-align: left;
  cursor: pointer;
}
.archived-group summary {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 8px 4px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  font-weight: 600;
  list-style: none;
  cursor: pointer;
}
.archived-group summary::-webkit-details-marker {
  display: none;
}
.archived-group summary .count {
  color: var(--yz-faint);
}
.archived-group .caret {
  transition: transform 120ms var(--yz-ease);
}
.archived-group[open] .caret {
  transform: rotate(90deg);
}
.archived-entry .task-row {
  color: var(--yz-muted);
  cursor: default;
}
.example-tag {
  flex: none;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--yz-subtle);
  color: var(--yz-muted);
  font-size: 10px;
  line-height: 16px;
}

.name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.meta-badge {
  padding: 1px 6px;
  border-radius: 999px;
  font-size: var(--yz-fs-xs);
  color: var(--yz-muted);
  background: var(--yz-subtle);
  white-space: nowrap;
}
.meta-badge.info {
  color: var(--yz-info);
  background: var(--yz-info-soft);
}
.meta-badge.accent {
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
}
.meta-badge.warning {
  color: var(--yz-warning);
  background: var(--yz-warning-soft);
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
