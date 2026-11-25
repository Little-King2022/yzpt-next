<script setup lang="ts">
import { matchesShortcut } from '../../app/shortcuts'
import YSelect from '../../ui/YSelect.vue'
import { useDialogLayer } from '../../ui/layers'
import { confirmAction } from '../../app/confirm'
import { computed, defineAsyncComponent, ref, watch } from 'vue'

import { api, unwrap } from '../../api/client'
import type { components } from '../../api/schema'
import { t, type TextKey } from '../../app/i18n'
import Icon from '../../app/Icon.vue'
import YSwitch from '../../ui/YSwitch.vue'
import { showContextMenu } from '../../app/contextMenu'
import { useWorkbench } from '../../stores/workbench'
import { useWorkbenchMode } from '../../stores/mode'
import { useToolLibrary, type LibraryEntry } from '../../stores/toolLibrary'
import { toolIcon, toolLabel } from '../../agentic/toolNames'

const CodeEditor = defineAsyncComponent(() => import('../../agentic/CodeEditor.vue'))
const library = useToolLibrary(),
  workbench = useWorkbench(),
  mode = useWorkbenchMode()
type Kind = LibraryEntry['kind']
const category = ref<Kind | 'all'>('all'),
  search = ref(''),
  selected = ref<LibraryEntry | null>(null)
const detailOpen = ref(false),
  editorOpen = ref(false),
  saving = ref(false),
  scriptError = ref('')
const { layer: detailLayer, canCloseOnEscape: canCloseDetailOnEscape } = useDialogLayer(() => detailOpen.value)
const { layer: editorLayer, canCloseOnEscape: canCloseEditorOnEscape } = useDialogLayer(() => editorOpen.value)
const remoteTools = ref<Record<string, unknown>[] | null>(null),
  probing = ref(false)
const kind = ref<Exclude<Kind, 'builtin'>>('script'),
  name = ref(''),
  title = ref(''),
  description = ref('')
const source = ref(''),
  parameters = ref('{}'),
  args = ref('[]'),
  revision = ref<string | null>(null)
const connection = ref<components['schemas']['MCPConnection']>({
  id: '',
  transport: 'streamable_http',
  enabled: false,
  timeout_seconds: 30,
})
const categories: { id: Kind | 'all'; label: TextKey; icon: string }[] = [
  { id: 'all', label: 'libraryAll', icon: 'apps' },
  { id: 'builtin', label: 'libraryBuiltin', icon: 'cube' },
  { id: 'script', label: 'libraryScripts', icon: 'code' },
  { id: 'mcp', label: 'libraryMCP', icon: 'plug_connected' },
  { id: 'skill', label: 'librarySkills', icon: 'sparkle' },
]
const scopes: Record<LibraryEntry['scope'], TextKey> = {
  builtin: 'libraryScopeBuiltin',
  project: 'libraryScopeProject',
  user: 'libraryScopeUser',
  application: 'libraryScopeApp',
}
function label(entry: LibraryEntry) {
  return entry.kind === 'builtin' ? toolLabel(entry.name) : entry.title
}
const filtered = computed(() =>
  library.entries.filter(
    (item) =>
      (category.value === 'all' || category.value === item.kind) &&
      [item.name, label(item), item.description]
        .join(' ')
        .toLowerCase()
        .includes(search.value.trim().toLowerCase()),
  ),
)
const groups = computed(() =>
  categories
    .filter((item) => item.id !== 'all')
    .map((item) => ({ ...item, items: filtered.value.filter((entry) => entry.kind === item.id) }))
    .filter((item) => item.items.length),
)
watch(
  () => workbench.workspace.path,
  () => {
    library.reset()
    detailOpen.value = false
    editorOpen.value = false
    selected.value = null
    if (workbench.workspace.path) void workbench.perform(library.refresh)
  },
  { immediate: true },
)
async function inspect(entry: LibraryEntry) {
  remoteTools.value = null
  await workbench.perform(async () => {
    selected.value = await library.detail(entry.id)
    detailOpen.value = true
  })
}
async function inspectMCP(entry: LibraryEntry) {
  probing.value = true
  await workbench.perform(async () => {
    const result = unwrap(
      await api().POST('/api/v1/agent/library/entries/{entry_id}/inspect-mcp', {
        params: { path: { entry_id: entry.id } },
      }),
    )
    if (selected.value?.id === entry.id) remoteTools.value = result
  })
  probing.value = false
}
function add(value: Exclude<Kind, 'builtin'>) {
  kind.value = value
  scriptError.value = ''
  selected.value = null
  revision.value = null
  name.value = ''
  title.value = ''
  description.value = ''
  parameters.value = '{}'
  args.value = '[]'
  source.value =
    value === 'skill'
      ? '---\nname: example-skill\ndescription: \n---\n\n'
      : 'def run(parameters, context):\n    return {}\n'
  connection.value = { id: '', transport: 'streamable_http', enabled: false, timeout_seconds: 30 }
  editorOpen.value = true
}
function edit(entry: LibraryEntry) {
  if (entry.kind === 'builtin') return
  kind.value = entry.kind
  scriptError.value = ''
  name.value = entry.name
  title.value = entry.title
  description.value = entry.description
  source.value = entry.source || ''
  parameters.value = JSON.stringify(entry.parameters, null, 2)
  revision.value = entry.revision
  if (entry.connection) {
    connection.value = { ...entry.connection }
    args.value = JSON.stringify(entry.connection.args || [], null, 2)
  }
  detailOpen.value = false
  editorOpen.value = true
}
async function save() {
  if (saving.value) return
  saving.value = true
  scriptError.value = ''
  await workbench.perform(async () => {
    if (kind.value === 'script') {
      try {
        const values = JSON.parse(parameters.value) as unknown
        if (!values || typeof values !== 'object' || Array.isArray(values))
          throw new Error(t('libraryObjectRequired'))
        unwrap(
          await api().POST('/api/v1/agent/library/scripts', {
            body: {
              definition: {
                name: name.value,
                display_name: title.value,
                description: description.value,
                source: source.value,
                example_parameters: values as Record<string, unknown>,
              },
              expected_revision: revision.value,
              observation_id: workbench.observationId || null,
            },
          }),
        )
      } catch (error) {
        scriptError.value = error instanceof Error ? error.message : t('error')
        return
      }
    } else if (kind.value === 'skill') {
      unwrap(
        await api().POST('/api/v1/agent/library/skills', {
          body: {
            name: name.value,
            content: source.value.replace(/\r\n/g, '\n'),
            expected_revision: revision.value,
          },
        }),
      )
    } else {
      const values = JSON.parse(args.value) as unknown
      if (!Array.isArray(values) || values.some((value) => typeof value !== 'string'))
        throw new Error(t('libraryArrayRequired'))
      const payload = { ...connection.value, id: name.value, args: values as string[] }
      if (payload.transport === 'streamable_http') {
        payload.command = null
        payload.cwd = null
        payload.args = []
      } else payload.url = null
      if (!payload.credential_ref) payload.credential_ref = null
      unwrap(
        await api().POST('/api/v1/agent/library/mcp', {
          body: { connection: payload, expected_revision: revision.value },
        }),
      )
    }
    editorOpen.value = false
    await library.refresh()
  })
  saving.value = false
}
async function remove(entry: LibraryEntry) {
  try {
    await confirmAction(`${t('libraryRemove')}「${label(entry)}」？`, t('confirm'), {
      confirmButtonText: t('libraryRemove'),
      cancelButtonText: t('cancel'),
      type: 'warning',
    })
  } catch {
    return
  }
  await workbench.perform(async () => {
    await library.change(entry, 'delete')
    detailOpen.value = false
  })
}
async function toggle(entry: LibraryEntry) {
  await workbench.perform(async () => {
    await library.change(entry, entry.enabled ? 'disable' : 'enable')
    if (selected.value?.id === entry.id) selected.value = await library.detail(entry.id)
  })
}
function addMenu(event: MouseEvent) {
  showContextMenu(event, [
    { label: t('libraryScripts'), icon: 'code', run: () => add('script') },
    { label: t('libraryMCP'), icon: 'plug_connected', run: () => add('mcp') },
    { label: t('librarySkills'), icon: 'book', run: () => add('skill') },
  ])
}
function rowMenu(event: MouseEvent, entry: LibraryEntry) {
  showContextMenu(
    event,
    [
      {
        label: t('details'),
        icon: 'info',
        shortcut: 'Enter',
        run: () => rowCommand(entry, 'details'),
      },
      entry.editable && { label: t('edit'), icon: 'edit', run: () => rowCommand(entry, 'edit') },
      entry.kind === 'mcp' && {
        label: t('libraryInspectMCP'),
        icon: 'arrow_clockwise',
        run: () => rowCommand(entry, 'inspect'),
      },
      entry.toggleable && {
        label: t(entry.enabled ? 'libraryDisable' : 'libraryEnable'),
        icon: entry.enabled ? 'dismiss' : 'checkmark',
        divided: true,
        run: () => toggle(entry),
      },
      entry.removable && {
        label: t('libraryRemove'),
        icon: 'delete',
        shortcut: 'Delete',
        danger: true,
        divided: true,
        run: () => rowCommand(entry, 'remove'),
      },
    ],
    label(entry),
  )
}
function rowKeys(event: KeyboardEvent, entry: LibraryEntry) {
  if (event.target !== event.currentTarget) return
  if (event.key === 'Enter') {
    event.preventDefault()
    void inspect(entry)
  } else if (matchesShortcut(event, 'Delete') && entry.removable) {
    event.preventDefault()
    void rowCommand(entry, 'remove')
  } else if (event.key === ' ' && entry.toggleable) {
    event.preventDefault()
    void toggle(entry)
  } else if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
    event.preventDefault()
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
    rowMenu(
      new MouseEvent('contextmenu', { clientX: rect.right - 200, clientY: rect.bottom }),
      entry,
    )
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    const rows = [...document.querySelectorAll<HTMLElement>('.tool-library .library-row')]
    const next =
      rows[rows.indexOf(event.currentTarget as HTMLElement) + (event.key === 'ArrowDown' ? 1 : -1)]
    if (next) {
      event.preventDefault()
      next.focus()
    }
  }
}
async function rowCommand(entry: LibraryEntry, command: string) {
  if (command === 'details') return inspect(entry)
  if (command === 'remove') return remove(entry)
  const detail = await library.detail(entry.id)
  if (command === 'edit') return edit(detail)
  if (command === 'inspect') {
    await inspect(entry)
    return inspectMCP(entry)
  }
}
</script>

<template>
  <section class="tool-library">
    <aside class="library-rail">
      <button class="library-back" @click="mode.libraryOpen = false">
        <Icon name="arrow_left" :size="18" />{{ t('libraryBack') }}
      </button>
      <h2>{{ t('toolLibrary') }}</h2>
      <nav :aria-label="t('toolLibrary')">
        <button
          v-for="item in categories"
          :key="item.id"
          :class="{ selected: category === item.id }"
          @click="category = item.id"
        >
          <Icon :name="item.icon" :size="19" /><span>{{ t(item.label) }}</span
          ><small>{{
            item.id === 'all'
              ? library.entries.length
              : library.entries.filter((entry) => entry.kind === item.id).length
          }}</small>
        </button>
      </nav>
      <div class="library-project">
        <Icon name="folder" :size="17" /><span>{{
          workbench.workspace.project?.name || t('libraryScopeProject')
        }}</span>
      </div>
    </aside>
    <main class="library-content">
      <header class="library-header">
        <h1>
          {{
            t(
              categories.find((item) => item.id === category)!.label === 'libraryAll'
                ? 'toolLibrary'
                : categories.find((item) => item.id === category)!.label,
            )
          }}
        </h1>
        <div class="library-toolbar">
          <label class="library-search"
            ><Icon name="search" :size="18" /><input
              v-model="search"
              :aria-label="t('librarySearch')"
              :placeholder="t('librarySearch')"
          /></label>
          <button
            class="agent-icon-button"
            :title="t('libraryRefresh')"
            :aria-label="t('libraryRefresh')"
            @click="workbench.perform(library.refresh)"
          >
            <Icon name="arrow_clockwise" :size="19" />
          </button>
          <button class="library-add" @click="addMenu">
            <Icon name="add" :size="17" />{{ t('libraryAdd')
            }}<Icon name="chevron_down" :size="13" />
          </button>
        </div>
      </header>
      <div v-if="library.loading && !library.entries.length" class="library-empty">
        <span class="spinner" />
      </div>
      <div v-else-if="!filtered.length" class="library-empty">
        <Icon name="search" :size="32" />
        <h3>{{ t('libraryEmpty') }}</h3>
        <button
          v-if="category !== 'builtin'"
          class="button"
          @click="add(category === 'all' ? 'script' : category)"
        >
          {{ t('libraryAdd') }}
        </button>
      </div>
      <section v-for="group in groups" :key="group.id" class="library-group">
        <h2>
          {{ t(group.label) }} <span>{{ group.items.length }}</span>
        </h2>
        <div class="library-table" role="table" :aria-label="t(group.label)">
          <div
            v-for="entry in group.items"
            :key="entry.id"
            class="library-row library-card"
            :class="{ inactive: !entry.enabled }"
            role="row"
            tabindex="0"
            data-own-keys
            @click="inspect(entry)"
            @keydown="rowKeys($event, entry)"
            @contextmenu="rowMenu($event, entry)"
          >
            <span class="library-symbol" :class="entry.kind" role="cell"
              ><Icon :name="entry.kind === 'builtin' ? toolIcon(entry.name) : group.icon" :size="17"
            /></span>
            <span class="library-row-copy" role="cell"
              ><strong>{{ label(entry) }}</strong
              ><span class="library-description"
                ><span class="library-scope">{{ t(scopes[entry.scope]) }}</span
                >{{ entry.kind === 'builtin' ? entry.name : entry.description || entry.name }}</span
              ></span
            >
            <span class="library-row-state" role="cell">
              <YSwitch
                :model-value="entry.enabled"
                :disabled="!entry.toggleable"
                :aria-label="
                  t(entry.enabled ? 'libraryDisable' : 'libraryEnable') + ' ' + label(entry)
                "
                @click.stop
                @update:model-value="toggle(entry)"
              />
            </span>
            <span class="library-row-actions" role="cell" @click.stop>
              <button
                class="agent-icon-button small"
                :aria-label="t('more')"
                :title="t('more')"
                tabindex="-1"
                @click="rowMenu($event, entry)"
              >
                <Icon name="more_horizontal" :size="16" />
              </button>
            </span>
          </div>
        </div>
      </section>
    </main>
    <el-dialog
      v-model="detailOpen"
      :z-index="detailLayer"
      :close-on-press-escape="canCloseDetailOnEscape"
      :title="selected ? label(selected) : ''"
      width="700px"
      append-to-body
      class="agent-dialog library-dialog"
    >
      <template v-if="selected"
        ><div class="library-detail-meta">
          <span class="status-tag">{{ t(scopes[selected.scope]) }}</span
          ><span class="status-tag">{{
            t(selected.enabled ? 'libraryEnabled' : 'libraryDisabled')
          }}</span
          ><code>{{ selected.name }}</code>
        </div>
        <p v-if="selected.description" class="library-detail-description">
          {{ selected.description }}
        </p>
        <dl class="library-properties">
          <template v-if="selected.path"
            ><dt>{{ t('libraryFile') }}</dt>
            <dd>{{ selected.path }}</dd></template
          ><template v-if="selected.version"
            ><dt>{{ t('libraryVersion') }}</dt>
            <dd class="mono">{{ selected.version.slice(0, 12) }}</dd></template
          >
        </dl>
        <CodeEditor
          v-if="detailOpen && selected.source"
          :key="selected.id"
          :model-value="selected.source"
          :language="selected.kind === 'script' ? 'python' : 'markdown'"
          :label="t(selected.kind === 'script' ? 'libraryPython' : 'codeEditorSkill')"
          read-only
        />
        <pre v-if="selected.kind === 'builtin'" class="library-code">{{
          JSON.stringify(selected.schema, null, 2)
        }}</pre>
        <button
          v-if="selected.connection"
          class="button"
          :disabled="probing"
          @click="inspectMCP(selected)"
        >
          <span v-if="probing" class="spinner small" />{{ t('libraryInspectMCP') }}
        </button>
        <pre v-if="remoteTools" class="library-code">{{
          JSON.stringify(remoteTools, null, 2)
        }}</pre>
        <pre v-if="selected.connection" class="library-code">{{
          JSON.stringify(selected.connection, null, 2)
        }}</pre>
      </template>
      <template #footer
        ><div v-if="selected" class="library-dialog-actions">
          <button v-if="selected.removable" class="button danger" @click="remove(selected)">
            {{ t('libraryRemove') }}</button
          ><span class="spacer" /><button
            v-if="selected.toggleable"
            class="button"
            @click="toggle(selected)"
          >
            {{ t(selected.enabled ? 'libraryDisable' : 'libraryEnable') }}</button
          ><button v-if="selected.editable" class="button primary" @click="edit(selected)">
            {{ t('libraryEdit') }}
          </button>
        </div></template
      >
    </el-dialog>
    <el-dialog
      v-model="editorOpen"
      :z-index="editorLayer"
      :title="revision ? t('libraryEdit') : t('libraryAdd')"
      width="760px"
      append-to-body
      class="agent-dialog library-dialog"
      :close-on-click-modal="!saving"
      :close-on-press-escape="!saving && canCloseEditorOnEscape"
      :show-close="!saving"
    >
      <el-form label-position="top" @submit.prevent="save">
        <div class="library-form-row">
          <el-form-item :label="t('libraryIdentifier')"
            ><el-input
              v-model="name"
              :disabled="!!revision || saving"
              :placeholder="
                kind === 'skill' ? 'observation-review' : 'query_experiment_name'
              " /></el-form-item
          ><el-form-item v-if="kind === 'script'" :label="t('libraryDisplayName')"
            ><el-input v-model="title" :disabled="saving"
          /></el-form-item>
        </div>
        <template v-if="kind === 'script'"
          ><el-form-item :label="t('description')"
            ><el-input v-model="description" :disabled="saving" /></el-form-item
          ><el-form-item :label="t('libraryParameters')"
            ><CodeEditor
              v-if="editorOpen"
              v-model="parameters"
              language="json"
              :read-only="saving"
              :label="t('libraryParameters')"
              class="library-parameters-editor"
              allow-save-shortcut
              @save="save" /></el-form-item
        ></template>
        <el-form-item
          v-if="kind !== 'mcp'"
          :label="kind === 'script' ? t('libraryPython') : 'SKILL.md'"
          ><CodeEditor
            v-if="editorOpen"
            v-model="source"
            :language="kind === 'script' ? 'python' : 'markdown'"
            :read-only="saving"
            :label="t(kind === 'script' ? 'libraryPython' : 'codeEditorSkill')"
            class="library-source-editor"
            allow-save-shortcut
            @save="save"
        /></el-form-item>
        <template v-else
          ><div class="library-form-row">
            <el-form-item :label="t('libraryTransport')"
              ><YSelect
                v-model="connection.transport"
                :options="[
                  { value: 'streamable_http', label: 'HTTP' },
                  { value: 'stdio', label: 'stdio' },
                ]"
                :aria-label="t('libraryTransport')"
                width="100%" /></el-form-item
            ><el-form-item :label="t('libraryState')"
              ><YSwitch v-model="connection.enabled" :label="t('libraryEnabled')"
            /></el-form-item>
          </div>
          <el-form-item
            v-if="connection.transport === 'streamable_http'"
            :label="t('serviceAddress')"
            ><el-input v-model="connection.url" placeholder="http://127.0.0.1:8000/mcp"
          /></el-form-item>
          <template v-else
            ><el-form-item :label="t('libraryCommand')"
              ><el-input
                v-model="connection.command"
                placeholder="C:\tools\server.exe" /></el-form-item
            ><el-form-item :label="t('libraryArguments')"
              ><el-input v-model="args" type="textarea" :rows="3" /></el-form-item
            ><el-form-item :label="t('libraryCwd')"
              ><el-input v-model="connection.cwd" /></el-form-item
          ></template>
          <el-form-item :label="t('credentialReference')"
            ><el-input v-model="connection.credential_ref" placeholder="YZPT_MCP_SERVICE_TOKEN"
          /></el-form-item>
        </template>
        <p v-if="scriptError" class="library-script-error" role="alert">
          <Icon name="error_circle" :size="15" />{{ scriptError }}
        </p> </el-form
      ><template #footer
        ><button class="button" :disabled="saving" @click="editorOpen = false">
          {{ t('cancel') }}</button
        ><button class="button primary" :disabled="saving || !name" @click="save">
          <span v-if="saving" class="spinner small" />{{
            t(kind === 'script' ? 'libraryValidateSave' : 'save')
          }}
        </button></template
      >
    </el-dialog>
  </section>
</template>

<style scoped>
:global(.library-dialog) {
  max-height: calc(100vh - 64px);
  margin-top: 32px;
  display: flex;
  flex-direction: column;
}
:global(.library-dialog .el-dialog__body) {
  overflow: auto;
  min-height: 0;
}
:global(.library-dialog .el-dialog__header),
:global(.library-dialog .el-dialog__footer) {
  flex: none;
}
.tool-library {
  display: flex;
  flex: 1;
  min-height: 0;
  background: var(--yz-panel);
  color: var(--yz-text);
}
.library-rail {
  width: 224px;
  flex: none;
  padding: 24px 16px 18px;
  border-right: 1px solid var(--yz-border);
  background: color-mix(in srgb, var(--yz-bg) 94%, var(--yz-panel));
  display: flex;
  flex-direction: column;
  gap: 22px;
}
.library-back {
  display: flex;
  align-items: center;
  gap: 9px;
  border: 0;
  background: transparent;
  color: var(--yz-muted);
  cursor: pointer;
  padding: 7px;
  font-size: 12px;
}
.library-rail h2 {
  font-size: 21px;
  margin: 0 10px;
  font-weight: 600;
  letter-spacing: -0.5px;
}
.library-rail nav {
  display: grid;
  gap: 5px;
}
.library-rail nav button {
  border: 0;
  background: transparent;
  color: var(--yz-text);
  display: flex;
  gap: 11px;
  align-items: center;
  padding: 12px;
  border-radius: var(--yz-radius-lg);
  cursor: pointer;
  text-align: left;
  font-size: 13px;
}
.library-rail nav button.selected,
.library-rail nav button:hover {
  background: var(--yz-hover);
}
.library-rail nav button.selected {
  font-weight: 600;
}
.library-rail nav small {
  margin-left: auto;
  font-weight: 400;
  color: var(--yz-muted);
  font-variant-numeric: tabular-nums;
}
.library-project {
  margin-top: auto;
  padding: 12px;
  color: var(--yz-muted);
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: 12px;
}
.library-project span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.library-content {
  overflow: auto;
  flex: 1;
  min-width: 0;
  padding: 40px clamp(24px, 4vw, 72px) 64px;
}
.library-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  margin: 0 auto 30px;
  max-width: 1040px;
}
.library-header h1 {
  font-size: 28px;
  letter-spacing: -1px;
  margin: 0;
  font-weight: 600;
  white-space: nowrap;
}
.library-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
}
.library-search {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 1px solid var(--yz-border);
  border-radius: 24px;
  padding: 10px 15px;
  color: var(--yz-muted);
}
.library-search input {
  outline: 0;
  border: 0;
  background: transparent;
  color: var(--yz-text);
  width: clamp(110px, 17vw, 240px);
  font: inherit;
  font-size: 13px;
}
.library-add {
  display: flex;
  align-items: center;
  gap: 7px;
  border: 0;
  background: var(--yz-text);
  color: var(--yz-panel);
  border-radius: 24px;
  padding: 11px 18px;
  cursor: pointer;
  font: inherit;
  font-size: 13px;
}
.library-group {
  max-width: 1040px;
  margin: 0 auto 30px;
}
.library-group h2 {
  font-size: 15px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0 0 6px;
}
.library-group h2 span {
  color: var(--yz-muted);
  font-size: 12px;
  font-weight: 400;
}
.library-table {
  display: flex;
  flex-direction: column;
}
.library-row {
  display: grid;
  grid-template-columns: 36px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 14px;
  padding: 12px 8px;
  border-bottom: 1px solid var(--yz-border);
  cursor: pointer;
  min-width: 0;
}
.library-row:last-child {
  border-bottom: 0;
}
.library-row:hover {
  background: color-mix(in srgb, var(--yz-hover) 60%, transparent);
}
.library-row:focus-visible {
  outline: 2px solid var(--yz-accent);
  outline-offset: -2px;
  border-radius: var(--yz-radius);
}
.library-symbol {
  width: 36px;
  height: 36px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  display: grid;
  place-items: center;
  color: var(--yz-accent);
  background: color-mix(in srgb, var(--yz-accent) 5%, var(--yz-panel));
}
.library-symbol.script {
  color: #547ab7;
  background: color-mix(in srgb, #547ab7 8%, var(--yz-panel));
}
.library-symbol.skill {
  color: #9870b6;
  background: color-mix(in srgb, #9870b6 8%, var(--yz-panel));
}
.library-row-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.library-row-copy strong {
  font-size: 13.5px;
  font-weight: 550;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.library-description {
  color: var(--yz-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
}
.library-scope {
  color: var(--yz-faint);
  margin-right: 8px;
}
.library-row-state,
.library-row-actions {
  display: flex;
  align-items: center;
}
.library-row.inactive .library-symbol {
  filter: grayscale(1);
  opacity: 0.7;
}
.library-row.inactive strong {
  color: var(--yz-muted);
}
.library-empty {
  display: grid;
  justify-items: center;
  gap: 15px;
  color: var(--yz-muted);
  padding-top: 100px;
}
.library-empty h3 {
  font-size: 15px;
  font-weight: 500;
  margin: 0;
}
.library-detail-meta,
.library-dialog-actions {
  display: flex;
  gap: 10px;
  align-items: center;
}
.library-detail-description {
  color: var(--yz-muted);
  line-height: 1.7;
  white-space: pre-line;
}
.library-properties {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 10px 20px;
  font-size: 12px;
}
.library-properties dt {
  color: var(--yz-muted);
}
.library-properties dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.library-code {
  background: var(--yz-subtle);
  border: 1px solid var(--yz-border);
  padding: 16px;
  border-radius: var(--yz-radius-lg);
  max-height: 350px;
  overflow: auto;
  font-size: 12px;
  line-height: 1.7;
  tab-size: 4;
}
.library-parameters-editor { max-height: 125px; }
.library-source-editor { height: 285px; }
.library-script-error {
  display: flex;
  align-items: baseline;
  gap: 6px;
  color: var(--yz-danger);
  overflow-wrap: anywhere;
}
.library-script-error :deep(svg) { flex: none; }
.library-form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 18px;
}
.library-form-row > * {
  min-width: 0;
}
@media (max-width: 1100px) {
  .library-rail {
    width: 190px;
  }
  .library-content {
    padding: 28px 24px;
  }
  .library-toolbar {
    gap: 7px;
  }
}
@media (max-width: 850px) {
  .library-rail {
    width: 160px;
    padding: 16px 8px;
  }
  .library-header {
    flex-wrap: wrap;
    gap: 18px;
  }
}
</style>
