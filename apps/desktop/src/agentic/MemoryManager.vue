<script setup lang="ts">
import { matchesShortcut } from '../app/shortcuts'
import { confirmAction } from '../app/confirm'
import { computed, onMounted, ref, watch } from 'vue'

import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSwitch from '../ui/YSwitch.vue'
import YSelect from '../ui/YSelect.vue'
import YSegmented from '../ui/YSegmented.vue'
import YDialog from '../ui/YDialog.vue'
import { showContextMenu } from '../app/contextMenu'

type Memory = components['schemas']['MemoryView']
type Kind = Memory['kind']
const workbench = useWorkbench()
const items = ref<Memory[]>([]),
  query = ref(''),
  scope = ref<'all' | 'user' | 'workspace' | 'all_projects'>('all'),
  status = ref<'active' | 'invalidated' | 'all'>('active'),
  selected = ref<Memory | null>(null),
  draft = ref(''),
  settings = ref<components['schemas']['MemorySettings']>({
    enabled: true,
    auto_recall: true,
    agent_write: true,
  })
const creating = ref(false),
  newContent = ref(''),
  newKind = ref<Kind>('preference'),
  newScope = ref<'user' | 'workspace'>('user')
const kinds: Record<Kind, TextKey> = {
  preference: 'memoryPreference',
  fact: 'memoryFact',
  procedure: 'memoryProcedure',
  reference: 'memoryReference',
}
let timer: ReturnType<typeof setTimeout> | undefined
async function load() {
  const crossProject = scope.value === 'all_projects'
  items.value = unwrap(
    await api().GET('/api/v1/agent/memories', {
      params: {
        query: {
          q: query.value,
          scope: crossProject ? 'all' : scope.value,
          status: status.value,
          all_workspaces: crossProject,
          limit: 200,
        },
      },
    }),
  )
  if (selected.value) selected.value = items.value.find((item) => item.id === selected.value!.id) || null
}
watch([query, scope, status], () => {
  clearTimeout(timer)
  timer = setTimeout(() => void workbench.perform(load), 180)
})
onMounted(() =>
  workbench.perform(async () => {
    settings.value = unwrap(await api().GET('/api/v1/agent/memory/settings'))
    await load()
  }),
)
async function saveSettings() {
  settings.value = unwrap(await api().PUT('/api/v1/agent/memory/settings', { body: settings.value }))
}
function select(item: Memory) {
  selected.value = item
  draft.value = item.content
}
async function patch(body: components['schemas']['MemoryUpdate']) {
  if (!selected.value) return
  selected.value = unwrap(
    await api().PATCH('/api/v1/agent/memories/{memory_id}', {
      params: { path: { memory_id: selected.value.id } },
      body,
    }),
  )
  await load()
}
async function remove() {
  if (!selected.value) return
  try {
    await confirmAction(t('memoryDeleteConfirm'), '', {
      confirmButtonText: t('remove'),
      cancelButtonText: t('cancel'),
      type: 'warning',
      confirmButtonClass: 'el-button--danger',
    })
  } catch {
    return
  }
  unwrap(
    await api().DELETE('/api/v1/agent/memories/{memory_id}', {
      params: { path: { memory_id: selected.value.id } },
    }),
  )
  selected.value = null
  await load()
}
async function create() {
  if (!newContent.value.trim()) return
  const item = unwrap(
    await api().POST('/api/v1/agent/memories', {
      body: { content: newContent.value.trim(), kind: newKind.value, scope: newScope.value, tags: [], pinned: false },
    }),
  )
  creating.value = false
  newContent.value = ''
  await load()
  select(item)
}
const dirty = computed(() => !!selected.value && draft.value.trim() !== selected.value.content)
const scopes = computed(() => [
  { value: 'all', label: t('all') },
  { value: 'user', label: t('memoryScopeUser') },
  { value: 'workspace', label: t('memoryScopeWorkspace') },
  { value: 'all_projects', label: t('memoryAllProjects') },
])
const statuses = computed(() => [
  { value: 'active', label: t('memoryActive') },
  { value: 'invalidated', label: t('memoryInvalidated') },
  { value: 'all', label: t('all') },
])
const kindOptions = computed(() =>
  (Object.entries(kinds) as [Kind, TextKey][]).map(([value, label]) => ({ value, label: t(label) })),
)
const newScopes = computed(() => [
  { value: 'user', label: t('memoryScopeUser') },
  { value: 'workspace', label: t('memoryScopeWorkspace') },
])
function toggleStatus() {
  if (selected.value)
    void workbench.perform(() =>
      patch({ status: selected.value!.status === 'active' ? 'invalidated' : 'active' }),
    )
}
function itemMenu(event: MouseEvent, item: Memory) {
  select(item)
  showContextMenu(
    event,
    [
      {
        label: t(item.status === 'active' ? 'invalidate' : 'restore'),
        icon: item.status === 'active' ? 'dismiss' : 'arrow_undo',
        run: toggleStatus,
      },
      { label: t('remove'), icon: 'delete', shortcut: 'Delete', danger: true, divided: true, run: () => workbench.perform(remove) },
    ],
    item.content.slice(0, 40),
  )
}
function itemKeys(event: KeyboardEvent, item: Memory) {
  if (matchesShortcut(event, 'Delete')) {
    event.preventDefault()
    select(item)
    void workbench.perform(remove)
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    const rows = [...(event.currentTarget as HTMLElement).closest('ul')!.querySelectorAll<HTMLElement>('button[role=option]')]
    const next = rows[rows.indexOf(event.currentTarget as HTMLElement) + (event.key === 'ArrowDown' ? 1 : -1)]
    if (next) {
      event.preventDefault()
      next.focus()
      next.click()
    }
  }
}
function draftKeys(event: KeyboardEvent) {
  if (matchesShortcut(event, 'Ctrl+Enter') || matchesShortcut(event, 'Ctrl+S')) {
    event.preventDefault()
    if (dirty.value) void workbench.perform(() => patch({ content: draft.value.trim() }))
  } else if (event.key === 'Escape' && dirty.value) {
    event.preventDefault()
    event.stopPropagation()
    draft.value = selected.value?.content || ''
  }
}
function createKeys(event: KeyboardEvent) {
  if (matchesShortcut(event, 'Ctrl+Enter')) {
    event.preventDefault()
    void workbench.perform(create)
  }
}
const date = (value?: string | null) => (value ? new Date(value).toLocaleString('zh-CN') : '—')
</script>
<template>
  <section class="memory-manager">
    <div class="settings-group memory-switches">
      <div class="settings-row">
        <span>{{ t('memoryEnabled') }}</span>
        <YSwitch v-model="settings.enabled" :aria-label="t('memoryEnabled')" @change="workbench.perform(saveSettings)" />
      </div>
      <div class="settings-row">
        <span>{{ t('memoryAutoRecall') }}</span>
        <YSwitch v-model="settings.auto_recall" :disabled="!settings.enabled" :aria-label="t('memoryAutoRecall')" @change="workbench.perform(saveSettings)" />
      </div>
      <div class="settings-row">
        <span>{{ t('memoryAgentWrite') }}</span>
        <YSwitch v-model="settings.agent_write" :disabled="!settings.enabled" :aria-label="t('memoryAgentWrite')" @change="workbench.perform(saveSettings)" />
      </div>
    </div>
    <div class="memory-toolbar">
      <el-input v-model="query" :placeholder="t('memorySearch')" clearable :aria-label="t('memorySearch')"><template #prefix><Icon name="search" :size="14" /></template></el-input>
      <YSelect v-model="scope" :options="scopes" :aria-label="t('memoryScope')" width="112px" />
      <YSelect v-model="status" :options="statuses" :aria-label="t('state')" width="112px" />
      <button class="button primary" @click="creating = true"><Icon name="add" :size="14" />{{ t('addMemory') }}</button>
    </div>
    <div class="memory-body">
      <ul class="memory-list" role="listbox" :aria-label="t('agenticMemory')">
        <li v-for="item in items" :key="item.id">
          <button role="option" :aria-selected="selected?.id === item.id" :class="{ active: selected?.id === item.id, invalid: item.status === 'invalidated' }" @click="select(item)" @contextmenu="itemMenu($event, item)" @keydown="itemKeys($event, item)">
            <span class="memory-content">{{ item.content }}</span>
            <span class="memory-meta">
              <span class="status-tag">{{ t(kinds[item.kind]) }}</span>
              <span class="status-tag">{{ item.scope === 'user' ? t('memoryScopeUser') : (item.workspace_name || t('memoryScopeWorkspace')) }}</span>
              <span v-if="item.experiment_name" class="status-tag">{{ item.experiment_name }}</span>
              <span v-if="item.status === 'invalidated'" class="status-tag failed">{{ t('memoryInvalidated') }}</span>
            </span>
          </button>
        </li>
        <li v-if="!items.length" class="panel-empty"><Icon name="brain_circuit" :size="22" /><span>{{ t('emptyMemories') }}</span></li>
      </ul>
      <article v-if="selected" class="memory-detail">
        <el-input v-model="draft" type="textarea" :rows="6" maxlength="2000" show-word-limit :aria-label="t('agenticMemory')" @keydown="draftKeys" />
        <dl class="task-facts">
          <dt>{{ t('source') }}</dt><dd>{{ selected.source?.actor === 'agent' ? t('memorySourceAgent') : t('memorySourceUser') }}<span v-if="selected.source?.run_id" class="mono muted"> {{ selected.source.run_id }}</span></dd>
          <dt>{{ t('startedAt') }}</dt><dd>{{ date(selected.created_at) }}</dd>
          <dt>{{ t('memoryUses') }}</dt><dd>{{ selected.use_count }}</dd>
          <template v-if="selected.invalidated_reason"><dt>{{ t('memoryInvalidated') }}</dt><dd>{{ selected.invalidated_reason }}</dd></template>
        </dl>
        <footer>
          <button class="button danger" @click="workbench.perform(remove)"><Icon name="delete" :size="14" />{{ t('remove') }}</button>
          <span class="spacer" />
          <button class="button" @click="toggleStatus">{{ t(selected.status === 'active' ? 'invalidate' : 'restore') }}</button>
          <button class="button primary" :disabled="!dirty" @click="workbench.perform(() => patch({ content: draft.trim() }))">{{ t('save') }}</button>
        </footer>
      </article>
    </div>
    <YDialog v-model:open="creating" :title="t('addMemory')" width="460px">
      <form class="y-dialog-body memory-create" @submit.prevent="workbench.perform(create)" @keydown="createKeys">
        <label class="field-stack">
          <span>{{ t('agenticMemory') }}</span>
          <el-input v-model="newContent" type="textarea" :rows="4" maxlength="2000" :aria-label="t('agenticMemory')" />
        </label>
        <div class="field-line">
          <span>{{ t('memoryScope') }}</span>
          <YSegmented v-model="newScope" :options="newScopes" :aria-label="t('memoryScope')" />
        </div>
        <div class="field-line">
          <span>{{ t('memoryKind') }}</span>
          <YSelect v-model="newKind" :options="kindOptions" :aria-label="t('memoryKind')" width="160px" />
        </div>
        <button type="submit" hidden />
      </form>
      <template #footer>
        <button class="button" type="button" @click="creating = false">{{ t('cancel') }}</button>
        <button class="button primary" type="button" :disabled="!newContent.trim()" @click="workbench.perform(create)">{{ t('save') }}</button>
      </template>
    </YDialog>
  </section>
</template>
