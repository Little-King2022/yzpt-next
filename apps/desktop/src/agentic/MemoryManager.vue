<script setup lang="ts">
import { matchesShortcut } from '../app/shortcuts'
import { confirmAction } from '../app/confirm'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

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
const emit = defineEmits<{ dirtyChange: [dirty: boolean]; savingChange: [saving: boolean] }>()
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
const saving = ref(false)
watch(saving, (value) => emit('savingChange', value), { flush: 'sync' })
let timer: ReturnType<typeof setTimeout> | undefined
let loadGeneration = 0
async function load() {
  const generation = ++loadGeneration
  const crossProject = scope.value === 'all_projects'
  const next = unwrap(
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
  if (generation !== loadGeneration) return
  items.value = next
  if (selected.value && !saving.value && !dirty.value) {
    selected.value = items.value.find((item) => item.id === selected.value!.id) || null
    draft.value = selected.value?.content ?? ''
  }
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
  if (saving.value) return
  selected.value = item
  draft.value = item.content
}
async function patch(body: components['schemas']['MemoryUpdate']) {
  if (!selected.value || saving.value) return
  const id = selected.value.id
  saving.value = true
  loadGeneration++
  try {
    const saved = unwrap(
      await api().PATCH('/api/v1/agent/memories/{memory_id}', {
        params: { path: { memory_id: id } },
        body,
      }),
    )
    if (selected.value?.id === id) {
      selected.value = saved
      if (body.content !== undefined) draft.value = saved.content
    }
    await load()
  } finally {
    saving.value = false
  }
}
async function remove() {
  if (!selected.value || saving.value) return
  const id = selected.value.id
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
  if (saving.value || selected.value?.id !== id) return
  saving.value = true
  loadGeneration++
  try {
    unwrap(
      await api().DELETE('/api/v1/agent/memories/{memory_id}', {
        params: { path: { memory_id: id } },
      }),
    )
    selected.value = null
    draft.value = ''
    await load()
  } finally {
    saving.value = false
  }
}
async function create() {
  if (!newContent.value.trim() || saving.value) return
  saving.value = true
  loadGeneration++
  try {
    const item = unwrap(
      await api().POST('/api/v1/agent/memories', {
        body: { content: newContent.value.trim(), kind: newKind.value, scope: newScope.value, tags: [], pinned: false },
      }),
    )
    creating.value = false
    newContent.value = ''
    await load()
    selected.value = item
    draft.value = item.content
  } finally {
    saving.value = false
  }
}
const dirty = computed(() => !!selected.value && draft.value.trim() !== selected.value.content)
watch(
  () => dirty.value || (creating.value && !!newContent.value.trim()),
  (value) => emit('dirtyChange', value),
  { immediate: true },
)
onBeforeUnmount(() => {
  loadGeneration++
  clearTimeout(timer)
  emit('dirtyChange', false)
  emit('savingChange', false)
})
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
  if (saving.value) return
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
  if (saving.value) return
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
  if (saving.value) return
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
      <el-input v-model="query" :disabled="saving" :placeholder="t('memorySearch')" clearable :aria-label="t('memorySearch')"><template #prefix><Icon name="search" :size="14" /></template></el-input>
      <YSelect v-model="scope" :disabled="saving" :options="scopes" :aria-label="t('memoryScope')" width="112px" />
      <YSelect v-model="status" :disabled="saving" :options="statuses" :aria-label="t('state')" width="112px" />
      <button class="button primary" :disabled="saving" @click="creating = true"><Icon name="add" :size="14" />{{ t('addMemory') }}</button>
    </div>
    <div class="memory-body">
      <ul class="memory-list" role="listbox" :aria-label="t('agenticMemory')">
        <li v-for="item in items" :key="item.id">
          <button role="option" :disabled="saving" :aria-selected="selected?.id === item.id" :class="{ active: selected?.id === item.id, invalid: item.status === 'invalidated' }" @click="select(item)" @contextmenu="itemMenu($event, item)" @keydown="itemKeys($event, item)">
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
        <el-input v-model="draft" :readonly="saving" type="textarea" :rows="6" maxlength="2000" show-word-limit :aria-label="t('agenticMemory')" @keydown="draftKeys" />
        <dl class="task-facts">
          <dt>{{ t('source') }}</dt><dd>{{ selected.source?.actor === 'agent' ? t('memorySourceAgent') : t('memorySourceUser') }}<span v-if="selected.source?.run_id" class="mono muted"> {{ selected.source.run_id }}</span></dd>
          <dt>{{ t('startedAt') }}</dt><dd>{{ date(selected.created_at) }}</dd>
          <dt>{{ t('memoryUses') }}</dt><dd>{{ selected.use_count }}</dd>
          <template v-if="selected.invalidated_reason"><dt>{{ t('memoryInvalidated') }}</dt><dd>{{ selected.invalidated_reason }}</dd></template>
        </dl>
        <footer>
          <button class="button danger" :disabled="saving" @click="workbench.perform(remove)"><Icon name="delete" :size="14" />{{ t('remove') }}</button>
          <span class="spacer" />
          <button class="button" :disabled="saving" @click="toggleStatus">{{ t(selected.status === 'active' ? 'invalidate' : 'restore') }}</button>
          <button class="button primary" :disabled="!dirty || saving" @click="workbench.perform(() => patch({ content: draft.trim() }))"><span v-if="saving" class="spinner small" />{{ t('save') }}</button>
        </footer>
      </article>
    </div>
    <YDialog v-model:open="creating" :title="t('addMemory')" width="460px">
      <form class="y-dialog-body memory-create" @submit.prevent="workbench.perform(create)" @keydown="createKeys">
        <label class="field-stack">
          <span>{{ t('agenticMemory') }}</span>
          <el-input v-model="newContent" :readonly="saving" type="textarea" :rows="4" maxlength="2000" :aria-label="t('agenticMemory')" />
        </label>
        <div class="field-line">
          <span>{{ t('memoryScope') }}</span>
          <YSegmented v-model="newScope" :disabled="saving" :options="newScopes" :aria-label="t('memoryScope')" />
        </div>
        <div class="field-line">
          <span>{{ t('memoryKind') }}</span>
          <YSelect v-model="newKind" :disabled="saving" :options="kindOptions" :aria-label="t('memoryKind')" width="160px" />
        </div>
        <button type="submit" hidden />
      </form>
      <template #footer>
        <button class="button" type="button" :disabled="saving" @click="creating = false">{{ t('cancel') }}</button>
        <button class="button primary" type="button" :disabled="!newContent.trim() || saving" @click="workbench.perform(create)"><span v-if="saving" class="spinner small" />{{ t('save') }}</button>
      </template>
    </YDialog>
  </section>
</template>
