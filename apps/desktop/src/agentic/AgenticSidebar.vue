<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { useAgent, type SortMode } from '../stores/agent'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t, format, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { useAgentic } from './workspace'
import { useCommands } from '../app/commands'

const agent = useAgent(),
  runState = useRuns(),
  workbench = useWorkbench(),
  mode = useWorkbenchMode(),
  panel = useAgentic(),
  commands = useCommands()
const EXPANDED = 'yzpt.agentic.folders.v1'
function savedExpansion(): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(EXPANDED) || '{}')
  } catch {
    return {}
  }
}
const expanded = ref<Record<string, boolean>>(savedExpansion())
const renaming = ref(''),
  draft = ref(''),
  dragged = ref(''),
  dropTarget = ref<string | null>(null)
const ACTIVE = ['queued', 'running', 'waiting_job']

const isGlobal = (entry: (typeof agent.conversations)[number]) => runState.homeSessionIds.includes(entry.session.id)
const globalEntries = computed(() => agent.conversations.filter(isGlobal))
const projectEntries = computed(() => agent.conversations.filter((entry) => !isGlobal(entry)))
const grouped = computed(() => {
  const byFolder = new Map<string, typeof agent.conversations>()
  for (const entry of projectEntries.value) {
    const key = entry.session.folder_id && runState.folders.some((f) => f.id === entry.session.folder_id) ? entry.session.folder_id : ''
    byFolder.set(key, [...(byFolder.get(key) || []), entry])
  }
  return byFolder
})
const folderOpen = (id: string) => expanded.value[id] !== false
function toggleFolder(id: string) {
  expanded.value = { ...expanded.value, [id]: !folderOpen(id) }
  try {
    localStorage.setItem(EXPANDED, JSON.stringify(expanded.value))
  } catch {
    // Expansion state is a viewer preference only.
  }
}
function newConversation() {
  void agent.newTask()
  if (mode.libraryOpen) mode.libraryOpen = false
}
function open(id: string) {
  mode.libraryOpen = false
  void workbench.perform(() => agent.openConversation(id))
}
async function beginRename(id: string, current: string) {
  renaming.value = id
  draft.value = current
  await nextTick()
  document.querySelector<HTMLInputElement>('.sidebar-rename')?.select()
}
function commitRename(kind: 'session' | 'folder') {
  const id = renaming.value
  renaming.value = ''
  const name = draft.value.trim()
  if (!id || !name) return
  void workbench.perform(() => (kind === 'folder' ? agent.renameFolder(id, name) : agent.rename(name, id)))
}
async function addFolder() {
  const folder = await workbench.perform(() => agent.createFolder(t('newFolder')))
  if (folder) await beginRename(folder.id, folder.name)
}
async function confirmDelete(message: string) {
  try {
    await ElMessageBox.confirm(message, '', {
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
      type: 'warning',
      confirmButtonClass: 'el-button--danger',
    })
    return true
  } catch {
    return false
  }
}
async function command(id: string, title: string, action: string) {
  if (action === 'rename') return beginRename(id, title)
  if (action === 'pin' || action === 'unpin')
    return workbench.perform(() => agent.patchSession(id, { pinned: action === 'pin', move: false }))
  if (action === 'title') return workbench.perform(() => agent.regenerateTitle(id))
  if (action === 'unfile') return workbench.perform(() => agent.moveConversation(id, null))
  if (action.startsWith('move:'))
    return workbench.perform(() => agent.moveConversation(id, action.slice(5)))
  if (action === 'delete' && (await confirmDelete(format('deleteConversationConfirm', title))))
    return workbench.perform(() => agent.deleteConversation(id))
}
async function folderCommand(id: string, name: string, action: string) {
  if (action === 'rename') return beginRename(id, name)
  if (action === 'delete' && (await confirmDelete(format('deleteFolderConfirm', name))))
    return workbench.perform(() => agent.deleteFolder(id))
}
function drop(folderId: string | null) {
  const id = dragged.value
  dragged.value = ''
  dropTarget.value = null
  const entry = agent.conversations.find((item) => item.session.id === id)
  if (entry && (entry.session.folder_id || null) !== folderId)
    void workbench.perform(() => agent.moveConversation(id, folderId))
}
const sorts: { value: SortMode; label: TextKey }[] = [
  { value: 'updated', label: 'sortUpdated' },
  { value: 'created', label: 'sortCreated' },
  { value: 'title', label: 'sortTitle' },
]
</script>
<template>
  <aside class="agentic-sidebar" :aria-label="t('conversations')">
    <div class="sidebar-top">
      <div class="brand-row">
        <Icon name="leaf_two" :size="18" /><strong>{{ workbench.workspace.project?.name || t('agenticHome') }}</strong>
        <span class="spacer" />
        <button class="agent-icon-button" :aria-label="t('collapseSidebar')" :title="t('collapseSidebar')" @click="panel.sidebarCollapsed = true"><Icon name="panel_left_contract" :size="16" /></button>
      </div>
      <nav class="primary-nav">
        <button class="nav-item new" :class="{ active: !agent.conversationId && !mode.libraryOpen }" @click="newConversation"><Icon name="chat_add" :size="17" />{{ t('newConversation') }}</button>
        <template v-if="workbench.workspace.path">
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'map' && panel.document === 'map' }" @click="panel.showDocument('map')"><Icon name="map" :size="17" />{{ t('map') }}</button>
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'map' && panel.document === 'overview' }" @click="panel.showDocument('overview')"><Icon name="beaker" :size="17" />{{ t('overview') }}</button>
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'map' && panel.document === 'tasks' }" @click="panel.showDocument('tasks')"><Icon name="task_list_square_ltr" :size="17" />{{ t('navJobs') }}</button>
          <button class="nav-item" :class="{ active: mode.libraryOpen }" @click="mode.libraryOpen = !mode.libraryOpen"><Icon name="apps" :size="17" />{{ t('toolLibrary') }}</button>
        </template>
        <template v-else>
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'projects' }" @click="panel.show('projects')"><Icon name="folder_open" :size="17" />{{ t('panelProjects') }}</button>
          <button class="nav-item" @click="commands.execute('project.new')"><Icon name="folder_add" :size="17" />{{ t('newProject') }}</button>
        </template>
      </nav>
    </div>
    <div class="history-head">
      <Icon :name="workbench.workspace.path ? 'folder_open' : 'globe'" :size="13" />
      <span>{{ t(workbench.workspace.path ? 'projectConversations' : 'globalConversations') }}</span>
      <span class="spacer" />
      <el-dropdown trigger="click" @command="agent.setSort">
        <button class="agent-icon-button small" :aria-label="t('sortBy')" :title="t('sortBy')"><Icon name="arrow_sort" :size="14" /></button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="item in sorts" :key="item.value" :command="item.value" :class="{ checked: agent.sort === item.value }">{{ t(item.label) }}</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <button class="agent-icon-button small" :aria-label="t('newConversation')" :title="t('newConversation')" @click="newConversation"><Icon name="chat_add" :size="15" /></button>
      <button class="agent-icon-button small" :aria-label="t('newFolder')" :title="t('newFolder')" @click="addFolder"><Icon name="folder_add" :size="15" /></button>
    </div>
    <div class="conversation-list" role="tree">
      <div
        v-for="folder in runState.folders"
        :key="folder.id"
        class="folder"
        role="treeitem"
        :aria-expanded="folderOpen(folder.id)"
        :class="{ 'drop-target': dropTarget === folder.id }"
        @dragover.prevent="dropTarget = folder.id"
        @dragleave="dropTarget = null"
        @drop.prevent="drop(folder.id)"
      >
        <div class="folder-row">
          <button class="folder-toggle" @click="toggleFolder(folder.id)">
            <Icon :name="folderOpen(folder.id) ? 'chevron_down' : 'chevron_right'" :size="12" /><Icon :name="folderOpen(folder.id) ? 'folder_open' : 'folder'" :size="15" />
            <input v-if="renaming === folder.id" v-model="draft" class="sidebar-rename" :aria-label="t('folderName')" maxlength="80" @click.stop @keydown.enter="commitRename('folder')" @keydown.escape="renaming = ''" @blur="commitRename('folder')" />
            <span v-else class="entry-title">{{ folder.name }}</span>
            <span class="count">{{ grouped.get(folder.id)?.length || '' }}</span>
          </button>
          <el-dropdown trigger="click" @command="(c: string) => folderCommand(folder.id, folder.name, c)">
            <button class="agent-icon-button small entry-more" :aria-label="t('more')"><Icon name="more_horizontal" :size="14" /></button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">{{ t('rename') }}</el-dropdown-item>
                <el-dropdown-item command="delete" divided>{{ t('remove') }}</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <div v-show="folderOpen(folder.id)" role="group" class="folder-children">
          <template v-for="entry in grouped.get(folder.id) || []" :key="entry.session.id">
            <div class="conversation-entry run-entry" :class="{ selected: entry.session.id === agent.conversationId }" draggable="true" role="treeitem" @dragstart="dragged = entry.session.id">
              <input v-if="renaming === entry.session.id" v-model="draft" class="sidebar-rename" :aria-label="t('taskName')" maxlength="120" @keydown.enter="commitRename('session')" @keydown.escape="renaming = ''" @blur="commitRename('session')" />
              <button v-else class="entry-open" @click="open(entry.session.id)">
                <span class="entry-dot" :class="entry.run.status" :data-active="ACTIVE.includes(entry.run.status)" />
                <span class="entry-title">{{ entry.session.title }}</span>
              </button>
              <el-dropdown trigger="click" @command="(c: string) => command(entry.session.id, entry.session.title, c)">
                <button class="agent-icon-button small entry-more" :aria-label="t('more')"><Icon name="more_horizontal" :size="14" /></button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="rename">{{ t('rename') }}</el-dropdown-item>
                    <el-dropdown-item command="title">{{ t('regenerateTitle') }}</el-dropdown-item>
                    <el-dropdown-item :command="entry.session.pinned ? 'unpin' : 'pin'">{{ t(entry.session.pinned ? 'unpin' : 'pin') }}</el-dropdown-item>
                    <el-dropdown-item command="unfile">{{ t('removeFromFolder') }}</el-dropdown-item>
                    <el-dropdown-item v-for="target in runState.folders.filter((f) => f.id !== folder.id)" :key="target.id" :command="'move:' + target.id">{{ t('moveToFolder') }}：{{ target.name }}</el-dropdown-item>
                    <el-dropdown-item command="delete" divided>{{ t('remove') }}</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </div>
      </div>
      <div class="root-drop" :class="{ 'drop-target': dropTarget === '' }" @dragover.prevent="dropTarget = ''" @dragleave="dropTarget = null" @drop.prevent="drop(null)">
        <div v-for="entry in grouped.get('') || []" :key="entry.session.id" class="conversation-entry run-entry" :class="{ selected: entry.session.id === agent.conversationId, pinned: entry.session.pinned }" draggable="true" role="treeitem" @dragstart="dragged = entry.session.id">
          <input v-if="renaming === entry.session.id" v-model="draft" class="sidebar-rename" :aria-label="t('taskName')" maxlength="120" @keydown.enter="commitRename('session')" @keydown.escape="renaming = ''" @blur="commitRename('session')" />
          <button v-else class="entry-open" @click="open(entry.session.id)">
            <span class="entry-dot" :class="entry.run.status" :data-active="ACTIVE.includes(entry.run.status)" />
            <span class="entry-title">{{ entry.session.title }}</span>
            <Icon v-if="entry.session.pinned" name="pin" :size="12" class="pin-mark" />
          </button>
          <el-dropdown trigger="click" @command="(c: string) => command(entry.session.id, entry.session.title, c)">
            <button class="agent-icon-button small entry-more" :aria-label="t('more')"><Icon name="more_horizontal" :size="14" /></button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">{{ t('rename') }}</el-dropdown-item>
                <el-dropdown-item command="title">{{ t('regenerateTitle') }}</el-dropdown-item>
                <el-dropdown-item :command="entry.session.pinned ? 'unpin' : 'pin'">{{ t(entry.session.pinned ? 'unpin' : 'pin') }}</el-dropdown-item>
                <el-dropdown-item v-for="target in runState.folders" :key="target.id" :command="'move:' + target.id">{{ t('moveToFolder') }}：{{ target.name }}</el-dropdown-item>
                <el-dropdown-item command="delete" divided>{{ t('remove') }}</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <div v-if="!agent.conversations.length" class="sidebar-empty"><Icon name="chat" :size="18" />{{ t('emptyConversations') }}</div>
      </div>
      <template v-if="globalEntries.length">
        <div class="history-head global-head"><Icon name="globe" :size="13" /><span>{{ t('globalConversations') }}</span><span class="count">{{ globalEntries.length }}</span></div>
        <div v-for="entry in globalEntries" :key="entry.session.id" class="conversation-entry run-entry global-entry" :class="{ selected: entry.session.id === agent.conversationId, pinned: entry.session.pinned }" role="treeitem">
          <input v-if="renaming === entry.session.id" v-model="draft" class="sidebar-rename" :aria-label="t('taskName')" maxlength="120" @keydown.enter="commitRename('session')" @keydown.escape="renaming = ''" @blur="commitRename('session')" />
          <button v-else class="entry-open" @click="open(entry.session.id)">
            <span class="entry-dot" :class="entry.run.status" :data-active="ACTIVE.includes(entry.run.status)" />
            <span class="entry-title">{{ entry.session.title }}</span>
            <Icon v-if="entry.session.pinned" name="pin" :size="12" class="pin-mark" />
          </button>
          <el-dropdown trigger="click" @command="(c: string) => command(entry.session.id, entry.session.title, c)">
            <button class="agent-icon-button small entry-more" :aria-label="t('more')"><Icon name="more_horizontal" :size="14" /></button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">{{ t('rename') }}</el-dropdown-item>
                <el-dropdown-item command="title">{{ t('regenerateTitle') }}</el-dropdown-item>
                <el-dropdown-item :command="entry.session.pinned ? 'unpin' : 'pin'">{{ t(entry.session.pinned ? 'unpin' : 'pin') }}</el-dropdown-item>
                <el-dropdown-item command="delete" divided>{{ t('remove') }}</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </template>
    </div>
    <button class="settings-entry" :aria-label="t('settings')" @click="panel.openSettings()">
      <Icon name="settings" :size="17" /><span>{{ t('settings') }}</span><span class="spacer" />
      <span class="model-dot" :class="{ ready: agent.config?.configured }" :title="agent.config?.config.model_id" />
    </button>
  </aside>
</template>
