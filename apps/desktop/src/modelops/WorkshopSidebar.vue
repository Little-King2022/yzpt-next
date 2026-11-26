<script setup lang="ts">
import { computed, ref } from 'vue'
import Icon from '../app/Icon.vue'
import { confirmAction } from '../app/confirm'
import { showContextMenu, type MenuEntry } from '../app/contextMenu'
import { format, t } from '../app/i18n'
import { useAgent } from '../stores/agent'
import { useModelops, type CvTask } from '../stores/modelops'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import TaskList from './TaskList.vue'
import NewTaskDialog from './dialogs/NewTaskDialog.vue'
import { mt } from './zh-CN'

/** Agentic sidebar content while the workshop is open: tasks and the selected task's CV chats. */
const store = useModelops(),
  agent = useAgent(),
  runState = useRuns(),
  workbench = useWorkbench()
const creating = ref(false)
async function choose(task: CvTask) {
  await workbench.perform(async () => {
    await store.select(task.id)
    await agent.enterWorkshop(task.id, task.conversation_ids)
  })
}
const conversations = computed(() => {
  const ids = new Set(store.selectedTask?.conversation_ids ?? [])
  return runState.sessionRecords
    .filter((session) => ids.has(session.id) && runState.modelopsSessionIds.includes(session.id))
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
})
type Session = (typeof runState.sessionRecords)[number]
async function removeConversation(session: Session) {
  try {
    await confirmAction(format('deleteConversationConfirm', session.title), '', {
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
      type: 'warning',
      danger: true,
    })
  } catch {
    return
  }
  await workbench.perform(() => agent.deleteConversation(session.id))
}
function sessionMenu(event: MouseEvent, session: Session) {
  const items: MenuEntry[] = [
    {
      label: t('openConversation'),
      icon: 'chat',
      shortcut: 'Enter',
      run: () => workbench.perform(() => agent.openConversation(session.id)),
    },
    {
      label: t('regenerateTitle'),
      icon: 'sparkle',
      divided: true,
      run: () => workbench.perform(() => agent.regenerateTitle(session.id)),
    },
    {
      label: t('remove'),
      icon: 'delete',
      shortcut: 'Delete',
      danger: true,
      divided: true,
      run: () => removeConversation(session),
    },
  ]
  showContextMenu(event, items, session.title)
}
function sessionKeys(event: KeyboardEvent, session: Session) {
  if (event.key === 'Delete') {
    event.preventDefault()
    void removeConversation(session)
  } else if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
    event.preventDefault()
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
    sessionMenu(
      new MouseEvent('contextmenu', { clientX: rect.left + 20, clientY: rect.bottom }),
      session,
    )
  }
}
</script>

<template>
  <div class="workshop-sidebar">
    <TaskList @select="choose" @create="creating = true" />
    <template v-if="store.selectedTask">
      <div class="history-head">
        <Icon name="chat" :size="13" />
        <span>{{ mt('cvAgent') }}</span>
        <span class="spacer" />
        <button
          class="agent-icon-button small"
          :aria-label="mt('cvAgent')"
          :title="mt('cvAgent')"
          @click="agent.newTask()"
        >
          <Icon name="chat_add" :size="15" />
        </button>
      </div>
      <div class="conversation-list">
        <div
          v-for="session in conversations"
          :key="session.id"
          class="entry"
          :class="{ active: session.id === agent.conversationId }"
          @contextmenu="sessionMenu($event, session)"
        >
          <button
            class="entry-open"
            @click="workbench.perform(() => agent.openConversation(session.id))"
            @keydown="sessionKeys($event, session)"
          >
            <span class="entry-title">{{ session.title }}</span>
          </button>
          <button
            class="agent-icon-button small entry-more"
            :aria-label="t('more')"
            :title="t('more')"
            tabindex="-1"
            @click="sessionMenu($event, session)"
          >
            <Icon name="more_horizontal" :size="14" />
          </button>
        </div>
      </div>
    </template>
    <NewTaskDialog v-model="creating" @created="choose" />
  </div>
</template>

<style scoped>
.workshop-sidebar {
  display: grid;
  align-content: start;
  gap: 6px;
  min-height: 0;
  overflow: auto;
  padding: 0 6px;
}
.entry {
  display: flex;
  align-items: center;
  border-radius: var(--yz-radius);
}
.entry:hover,
.entry.active {
  background: var(--yz-hover);
}
.entry.active {
  background: var(--yz-selected);
}
.entry-open {
  display: flex;
  flex: 1;
  min-width: 0;
  align-items: center;
  min-height: 31px;
  padding: 0 8px;
  border: 0;
  background: transparent;
  color: var(--yz-text);
  text-align: left;
  cursor: pointer;
}
.entry-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.entry-more {
  margin-right: 3px;
  opacity: 0;
}
.entry:hover .entry-more,
.entry:focus-within .entry-more {
  opacity: 1;
}
</style>
