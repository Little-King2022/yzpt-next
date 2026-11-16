<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'

type Memory = components['schemas']['MemoryView']
type Kind = Memory['kind']
const workbench = useWorkbench()
const items = ref<Memory[]>([]),
  query = ref(''),
  scope = ref<'all' | 'user' | 'workspace'>('all'),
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
  items.value = unwrap(
    await api().GET('/api/v1/agent/memories', {
      params: { query: { q: query.value, scope: scope.value, status: status.value, limit: 200 } },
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
    await ElMessageBox.confirm(t('memoryDeleteConfirm'), '', {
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
const date = (value?: string | null) => (value ? new Date(value).toLocaleString('zh-CN') : '—')
</script>
<template>
  <section class="memory-manager">
    <div class="memory-switches">
      <el-switch v-model="settings.enabled" :active-text="t('memoryEnabled')" @change="workbench.perform(saveSettings)" />
      <el-switch v-model="settings.auto_recall" :disabled="!settings.enabled" :active-text="t('memoryAutoRecall')" @change="workbench.perform(saveSettings)" />
      <el-switch v-model="settings.agent_write" :disabled="!settings.enabled" :active-text="t('memoryAgentWrite')" @change="workbench.perform(saveSettings)" />
    </div>
    <div class="memory-toolbar">
      <el-input v-model="query" :placeholder="t('memorySearch')" clearable :aria-label="t('memorySearch')"><template #prefix><Icon name="search" :size="14" /></template></el-input>
      <el-select v-model="scope" :aria-label="t('memoryScope')" style="width: 110px">
        <el-option value="all" :label="t('all')" /><el-option value="user" :label="t('memoryScopeUser')" /><el-option value="workspace" :label="t('memoryScopeWorkspace')" />
      </el-select>
      <el-select v-model="status" :aria-label="t('state')" style="width: 120px">
        <el-option value="active" :label="t('memoryActive')" /><el-option value="invalidated" :label="t('memoryInvalidated')" /><el-option value="all" :label="t('all')" />
      </el-select>
      <button class="button" @click="creating = true"><Icon name="add" :size="14" />{{ t('addMemory') }}</button>
    </div>
    <div class="memory-body">
      <ul class="memory-list" role="listbox" :aria-label="t('agenticMemory')">
        <li v-for="item in items" :key="item.id">
          <button role="option" :aria-selected="selected?.id === item.id" :class="{ active: selected?.id === item.id, invalid: item.status === 'invalidated' }" @click="select(item)">
            <span class="memory-content">{{ item.content }}</span>
            <span class="memory-meta"><span class="status-tag">{{ t(kinds[item.kind]) }}</span><span class="status-tag">{{ t(item.scope === 'user' ? 'memoryScopeUser' : 'memoryScopeWorkspace') }}</span><span v-if="item.status === 'invalidated'" class="status-tag failed">{{ t('memoryInvalidated') }}</span></span>
          </button>
        </li>
        <li v-if="!items.length" class="panel-empty"><Icon name="brain_circuit" :size="22" /><span>{{ t('emptyMemories') }}</span></li>
      </ul>
      <article v-if="selected" class="memory-detail">
        <el-input v-model="draft" type="textarea" :rows="6" maxlength="2000" show-word-limit :aria-label="t('agenticMemory')" />
        <dl class="task-facts">
          <dt>{{ t('source') }}</dt><dd>{{ selected.source?.actor === 'agent' ? t('memorySourceAgent') : t('memorySourceUser') }}<span v-if="selected.source?.run_id" class="mono muted"> {{ selected.source.run_id }}</span></dd>
          <dt>{{ t('startedAt') }}</dt><dd>{{ date(selected.created_at) }}</dd>
          <dt>{{ t('memoryUses') }}</dt><dd>{{ selected.use_count }}</dd>
          <template v-if="selected.invalidated_reason"><dt>{{ t('memoryInvalidated') }}</dt><dd>{{ selected.invalidated_reason }}</dd></template>
        </dl>
        <footer>
          <button class="button danger" @click="workbench.perform(remove)"><Icon name="delete" :size="14" />{{ t('remove') }}</button>
          <span class="spacer" />
          <button class="button" @click="workbench.perform(() => patch({ status: selected!.status === 'active' ? 'invalidated' : 'active' }))">{{ t(selected.status === 'active' ? 'invalidate' : 'restore') }}</button>
          <button class="button primary" :disabled="!dirty" @click="workbench.perform(() => patch({ content: draft.trim() }))">{{ t('save') }}</button>
        </footer>
      </article>
    </div>
    <el-dialog v-model="creating" :title="t('addMemory')" width="440px" append-to-body class="agent-dialog">
      <el-form label-position="top">
        <el-form-item :label="t('agenticMemory')"><el-input v-model="newContent" type="textarea" :rows="4" maxlength="2000" /></el-form-item>
        <el-form-item :label="t('memoryScope')">
          <el-radio-group v-model="newScope"><el-radio value="user">{{ t('memoryScopeUser') }}</el-radio><el-radio value="workspace">{{ t('memoryScopeWorkspace') }}</el-radio></el-radio-group>
        </el-form-item>
        <el-form-item :label="t('memoryKind')">
          <el-select v-model="newKind"><el-option v-for="(label, value) in kinds" :key="value" :value="value" :label="t(label)" /></el-select>
        </el-form-item>
      </el-form>
      <template #footer><button class="button" @click="creating = false">{{ t('cancel') }}</button><button class="button primary" :disabled="!newContent.trim()" @click="workbench.perform(create)">{{ t('save') }}</button></template>
    </el-dialog>
  </section>
</template>
