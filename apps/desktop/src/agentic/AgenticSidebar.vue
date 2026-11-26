<script setup lang="ts">
import { matchesShortcut } from '../app/shortcuts'
import { confirmAction } from '../app/confirm'
import { computed, nextTick, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'

import { useAgent, type SortMode } from '../stores/agent'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t, format, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { useAgentic } from './workspace'
import { useCommands } from '../app/commands'
import { showContextMenu, type MenuEntry } from '../app/contextMenu'
import { useDeveloper } from '../stores/developer'
import WorkshopSidebar from '../modelops/WorkshopSidebar.vue'
import { mt } from '../modelops/zh-CN'

const developer = useDeveloper()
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
const historyInput = ref<HTMLInputElement>()
const historyBusy = ref(false)
const maxHistoryBytes = 20 * 1024 * 1024

async function downloadHistory(sessionId?: string) {
  if (historyBusy.value) return
  historyBusy.value = true
  try {
    await workbench.perform(async () => {
      const archive = sessionId
        ? unwrap(await api().GET('/api/v1/agent/sessions/{session_id}/history', {
            params: { path: { session_id: sessionId } },
          }))
        : unwrap(await api().GET('/api/v1/agent/history'))
      if (await window.yzpt.history.save(JSON.stringify(archive))) ElMessage.success(t('historyExported'))
    })
  } finally {
    historyBusy.value = false
  }
}
async function uploadHistory(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || historyBusy.value) return
  const workspace = workbench.workspace.path
  historyBusy.value = true
  try {
    await workbench.perform(async () => {
      if (file.size > maxHistoryBytes) throw new Error(t('historyTooLarge'))
      let body: components['schemas']['ChatHistory']
      try {
        body = JSON.parse(await file.text())
      } catch {
        throw new Error(t('historyInvalid'))
      }
      if (workspace !== workbench.workspace.path) throw new Error(t('classicTargetUnavailable'))
      const result = unwrap(await api().POST('/api/v1/agent/history', { body }))
      ElMessage.success(format('historyImported', result.conversation_ids.length))
      if (workspace !== workbench.workspace.path) return
      await agent.refresh()
      if (result.conversation_ids[0]) open(result.conversation_ids[0])
    })
  } finally {
    historyBusy.value = false
  }
}
function historyMenu(event: MouseEvent) {
  showContextMenu(event, [
    { label: t('importHistory'), icon: 'arrow_upload', run: () => historyInput.value?.click() },
    { label: t('exportHistory'), icon: 'arrow_download', run: () => downloadHistory() },
  ], t('chatHistory'))
}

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
async function newConversation() {
  mode.modelopsOpen = false
  if (mode.libraryOpen) mode.libraryOpen = false
  await agent.leaveWorkshop()
  await agent.newTask()
}
async function open(id: string) {
  mode.libraryOpen = false
  mode.modelopsOpen = false
  await agent.leaveWorkshop()
  await workbench.perform(() => agent.openConversation(id))
}
async function beginRename(id: string, current: string) {
  renaming.value = id
  draft.value = current
  await nextTick()
  const input = document.querySelector<HTMLInputElement>('.sidebar-rename')
  input?.focus()
  input?.select()
}
function commitRename(kind: 'session' | 'folder') {
  const id = renaming.value
  if (!id) return
  renaming.value = ''
  focusRow(id)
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
    await confirmAction(message, '', {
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
type Entry = (typeof agent.conversations)[number]
/** One menu for right-click, the row's more button and the context-menu key. */
function sessionMenu(event: MouseEvent, entry: Entry) {
  const id = entry.session.id,
    title = entry.session.title,
    global = isGlobal(entry),
    folderId = entry.session.folder_id || null
  const items: (MenuEntry | false)[] = [
    { label: t('openConversation'), icon: 'chat', shortcut: 'Enter', run: () => open(id) },
    { label: t('rename'), icon: 'rename', shortcut: 'F2', divided: true, run: () => command(id, title, 'rename') },
    { label: t('regenerateTitle'), icon: 'sparkle', run: () => command(id, title, 'title') },
    { label: t('exportConversation'), icon: 'arrow_download', run: () => downloadHistory(id) },
    {
      label: t(entry.session.pinned ? 'unpin' : 'pin'),
      icon: 'pin',
      run: () => command(id, title, entry.session.pinned ? 'unpin' : 'pin'),
    },
    !global && !!folderId && { label: t('removeFromFolder'), icon: 'folder', run: () => command(id, title, 'unfile') },
    ...(global
      ? []
      : runState.folders
          .filter((folder) => folder.id !== folderId)
          .map((folder, index) => ({
            label: `${t('moveToFolder')}：${folder.name}`,
            icon: 'folder_open',
            divided: index === 0,
            run: () => command(id, title, 'move:' + folder.id),
          }))),
    { label: t('remove'), icon: 'delete', shortcut: 'Delete', danger: true, divided: true, run: () => command(id, title, 'delete') },
    developer.enabled && {
      label: t('devCopySessionId'),
      icon: 'copy',
      divided: true,
      run: () => navigator.clipboard.writeText(id),
    },
  ]
  showContextMenu(event, items, title)
}
function folderMenu(event: MouseEvent, id: string, name: string) {
  showContextMenu(
    event,
    [
      { label: t(folderOpen(id) ? 'collapseFolder' : 'expandFolder'), icon: folderOpen(id) ? 'chevron_down' : 'chevron_right', run: () => toggleFolder(id) },
      { label: t('rename'), icon: 'rename', shortcut: 'F2', divided: true, run: () => folderCommand(id, name, 'rename') },
      { label: t('remove'), icon: 'delete', shortcut: 'Delete', danger: true, divided: true, run: () => folderCommand(id, name, 'delete') },
    ],
    name,
  )
}
function sortMenu(event: MouseEvent) {
  showContextMenu(
    event,
    sorts.map((item) => ({ label: t(item.label), checked: agent.sort === item.value, run: () => agent.setSort(item.value) })),
    t('sortBy'),
  )
}
/** Opens the row menu from the keyboard, anchored under the focused row. */
function keyboardMenu(event: KeyboardEvent, show: (event: MouseEvent) => void) {
  event.preventDefault()
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  show(new MouseEvent('contextmenu', { clientX: rect.left + 24, clientY: rect.bottom }))
}
/** Keyboard on a focused row: F2 rename, Delete remove, arrows move between rows. */
function entryKeys(event: KeyboardEvent, entry: Entry) {
  if (event.key === 'F2') {
    event.preventDefault()
    void command(entry.session.id, entry.session.title, 'rename')
  } else if (matchesShortcut(event, 'Delete')) {
    event.preventDefault()
    void command(entry.session.id, entry.session.title, 'delete')
  } else if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10'))
    keyboardMenu(event, (menu) => sessionMenu(menu, entry))
  else rowNavigation(event)
}
function folderKeys(event: KeyboardEvent, id: string, name: string) {
  if (event.key === 'F2') {
    event.preventDefault()
    void folderCommand(id, name, 'rename')
  } else if (matchesShortcut(event, 'Delete')) {
    event.preventDefault()
    void folderCommand(id, name, 'delete')
  } else if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10'))
    keyboardMenu(event, (menu) => folderMenu(menu, id, name))
  else if (event.key === 'ArrowRight' && !folderOpen(id)) toggleFolder(id)
  else if (event.key === 'ArrowLeft' && folderOpen(id)) toggleFolder(id)
  else rowNavigation(event)
}
function rowNavigation(event: KeyboardEvent) {
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  const rows = [...document.querySelectorAll<HTMLElement>('.agentic-sidebar .row-focus')]
  const index = rows.indexOf(event.currentTarget as HTMLElement)
  const next =
    event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 : index + (event.key === 'ArrowDown' ? 1 : -1)
  if (rows[next]) {
    event.preventDefault()
    rows[next].focus()
  }
}
function focusRow(id: string) {
  void nextTick(() => document.querySelector<HTMLElement>(`.agentic-sidebar [data-row="${id}"]`)?.focus())
}
function cancelRename() {
  const id = renaming.value
  renaming.value = ''
  focusRow(id)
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
        <button class="nav-item new" :class="{ active: !agent.conversationId && !mode.libraryOpen && !mode.modelopsOpen }" @click="newConversation"><Icon name="chat_add" :size="17" />{{ t('newConversation') }}</button>
        <template v-if="workbench.workspace.path">
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'map' && panel.document === 'map' }" @click="panel.showDocument('map')"><Icon name="map" :size="17" />{{ t('map') }}</button>
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'map' && panel.document === 'overview' }" @click="panel.showDocument('overview')"><Icon name="beaker" :size="17" />{{ t('overview') }}</button>
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'map' && panel.document === 'tasks' }" @click="panel.showDocument('tasks')"><Icon name="task_list_square_ltr" :size="17" />{{ t('navJobs') }}</button>
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'map' && panel.document === 'phenotyping' }" @click="panel.showDocument('phenotyping')"><Icon name="beaker" :size="17" />{{ t('phenotyping') }}</button>
          <button class="nav-item" :class="{ active: mode.libraryOpen }" @click="mode.libraryOpen = !mode.libraryOpen"><Icon name="apps" :size="17" />{{ t('toolLibrary') }}</button>
        </template>
        <template v-else>
          <button class="nav-item" :class="{ active: panel.panelOpen && panel.tab === 'projects' }" @click="panel.show('projects')"><Icon name="folder_open" :size="17" />{{ t('panelProjects') }}</button>
          <button class="nav-item" @click="commands.execute('project.new')"><Icon name="folder_add" :size="17" />{{ t('newProject') }}</button>
        </template>
        <button class="nav-item" :class="{ active: mode.modelopsOpen }" data-nav="modelops" @click="mode.modelopsOpen = !mode.modelopsOpen"><Icon name="brain_circuit" :size="17" />{{ mt('title') }}</button>
      </nav>
    </div>
    <input ref="historyInput" hidden type="file" accept=".json,application/json" @change="uploadHistory" />
    <WorkshopSidebar v-if="mode.modelopsOpen" />
    <template v-else>
    <div class="history-head">
      <Icon :name="workbench.workspace.path ? 'folder_open' : 'globe'" :size="13" />
      <span>{{ t(workbench.workspace.path ? 'projectConversations' : 'globalConversations') }}</span>
      <span class="spacer" />
      <button class="agent-icon-button small" :aria-label="t('chatHistory')" :title="t('chatHistory')" :disabled="historyBusy" @click="historyMenu"><Icon name="more_horizontal" :size="15" /></button>
      <button class="agent-icon-button small" :aria-label="t('sortBy')" :title="t('sortBy')" @click="sortMenu"><Icon name="arrow_sort" :size="14" /></button>
      <button class="agent-icon-button small" :aria-label="t('newConversation')" :title="t('newConversation')" @click="newConversation"><Icon name="chat_add" :size="15" /></button>
      <button class="agent-icon-button small" :aria-label="t('newFolder')" :title="t('newFolder')" @click="addFolder"><Icon name="folder_add" :size="15" /></button>
    </div>
    <div class="conversation-list" role="tree" :aria-label="t('conversations')" data-own-keys>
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
        <div class="folder-row" @contextmenu="folderMenu($event, folder.id, folder.name)">
          <input v-if="renaming === folder.id" v-model="draft" class="sidebar-rename" :aria-label="t('folderName')" maxlength="80" @keydown.enter.prevent="commitRename('folder')" @keydown.escape.stop.prevent="cancelRename" @blur="commitRename('folder')" />
          <button v-else class="folder-toggle row-focus" :data-row="folder.id" @click="toggleFolder(folder.id)" @keydown="folderKeys($event, folder.id, folder.name)">
            <Icon :name="folderOpen(folder.id) ? 'chevron_down' : 'chevron_right'" :size="12" /><Icon :name="folderOpen(folder.id) ? 'folder_open' : 'folder'" :size="15" />
            <span class="entry-title">{{ folder.name }}</span>
            <span class="count">{{ grouped.get(folder.id)?.length || '' }}</span>
          </button>
          <button class="agent-icon-button small entry-more" :aria-label="t('more')" :title="t('more')" tabindex="-1" @click="folderMenu($event, folder.id, folder.name)"><Icon name="more_horizontal" :size="14" /></button>
        </div>
        <div v-show="folderOpen(folder.id)" role="group" class="folder-children">
          <div
            v-for="entry in grouped.get(folder.id) || []"
            :key="entry.session.id"
            class="conversation-entry run-entry"
            :class="{ selected: entry.session.id === agent.conversationId }"
            draggable="true"
            role="treeitem"
            :aria-selected="entry.session.id === agent.conversationId"
            @dragstart="dragged = entry.session.id"
            @contextmenu="sessionMenu($event, entry)"
          >
            <input v-if="renaming === entry.session.id" v-model="draft" class="sidebar-rename" :aria-label="t('taskName')" maxlength="120" @keydown.enter.prevent="commitRename('session')" @keydown.escape.stop.prevent="cancelRename" @blur="commitRename('session')" />
            <button v-else class="entry-open row-focus" :data-row="entry.session.id" @click="open(entry.session.id)" @keydown="entryKeys($event, entry)">
              <span class="entry-dot" :class="entry.run.status" :data-active="ACTIVE.includes(entry.run.status)" />
              <span class="entry-title">{{ entry.session.title }}</span>
              <Icon v-if="entry.session.pinned" name="pin" :size="12" class="pin-mark" />
            </button>
            <button class="agent-icon-button small entry-more" :aria-label="t('more')" :title="t('more')" tabindex="-1" @click="sessionMenu($event, entry)"><Icon name="more_horizontal" :size="14" /></button>
          </div>
        </div>
      </div>
      <div class="root-drop" :class="{ 'drop-target': dropTarget === '' }" @dragover.prevent="dropTarget = ''" @dragleave="dropTarget = null" @drop.prevent="drop(null)">
        <div
          v-for="entry in grouped.get('') || []"
          :key="entry.session.id"
          class="conversation-entry run-entry"
          :class="{ selected: entry.session.id === agent.conversationId, pinned: entry.session.pinned }"
          draggable="true"
          role="treeitem"
          :aria-selected="entry.session.id === agent.conversationId"
          @dragstart="dragged = entry.session.id"
          @contextmenu="sessionMenu($event, entry)"
        >
          <input v-if="renaming === entry.session.id" v-model="draft" class="sidebar-rename" :aria-label="t('taskName')" maxlength="120" @keydown.enter.prevent="commitRename('session')" @keydown.escape.stop.prevent="cancelRename" @blur="commitRename('session')" />
          <button v-else class="entry-open row-focus" :data-row="entry.session.id" @click="open(entry.session.id)" @keydown="entryKeys($event, entry)">
            <span class="entry-dot" :class="entry.run.status" :data-active="ACTIVE.includes(entry.run.status)" />
            <span class="entry-title">{{ entry.session.title }}</span>
            <Icon v-if="entry.session.pinned" name="pin" :size="12" class="pin-mark" />
          </button>
          <button class="agent-icon-button small entry-more" :aria-label="t('more')" :title="t('more')" tabindex="-1" @click="sessionMenu($event, entry)"><Icon name="more_horizontal" :size="14" /></button>
        </div>
        <div v-if="!agent.conversations.length" class="sidebar-empty"><Icon name="chat" :size="18" />{{ t('emptyConversations') }}</div>
      </div>
      <template v-if="globalEntries.length">
        <div class="history-head global-head"><Icon name="globe" :size="13" /><span>{{ t('globalConversations') }}</span><span class="count">{{ globalEntries.length }}</span></div>
        <div
          v-for="entry in globalEntries"
          :key="entry.session.id"
          class="conversation-entry run-entry global-entry"
          :class="{ selected: entry.session.id === agent.conversationId, pinned: entry.session.pinned }"
          role="treeitem"
          :aria-selected="entry.session.id === agent.conversationId"
          @contextmenu="sessionMenu($event, entry)"
        >
          <input v-if="renaming === entry.session.id" v-model="draft" class="sidebar-rename" :aria-label="t('taskName')" maxlength="120" @keydown.enter.prevent="commitRename('session')" @keydown.escape.stop.prevent="cancelRename" @blur="commitRename('session')" />
          <button v-else class="entry-open row-focus" :data-row="entry.session.id" @click="open(entry.session.id)" @keydown="entryKeys($event, entry)">
            <span class="entry-dot" :class="entry.run.status" :data-active="ACTIVE.includes(entry.run.status)" />
            <span class="entry-title">{{ entry.session.title }}</span>
            <Icon v-if="entry.session.pinned" name="pin" :size="12" class="pin-mark" />
          </button>
          <button class="agent-icon-button small entry-more" :aria-label="t('more')" :title="t('more')" tabindex="-1" @click="sessionMenu($event, entry)"><Icon name="more_horizontal" :size="14" /></button>
        </div>
      </template>
    </div>
    </template>
  </aside>
</template>
