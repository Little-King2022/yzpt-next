<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, scopeHeader, unwrap } from '../api/client'
import { useAgent } from '../stores/agent'
import { useBot } from '../stores/bot'
import { useSettingsDialog } from '../stores/settings'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AgentPlan from '../agent/components/AgentPlan.vue'
import AgentArtifact from '../agent/components/AgentArtifact.vue'
import AttachmentPreview from './AttachmentPreview.vue'
import OfficeArtifact from './OfficeArtifact.vue'
import TaskDetail from './TaskDetail.vue'
import WebSourceList from './WebSourceList.vue'
import { webSources } from './webSources'
import ProjectLauncher from '../shell/ProjectLauncher.vue'
import { toolLabel } from './toolNames'
import { useAgentic, type PanelTab } from './workspace'
import { codeChangeDraftPath } from './agui'

type Task = components['schemas']['TaskView']
const agent = useAgent(),
  bot = useBot(),
  settings = useSettingsDialog(),
  runState = useRuns(),
  workbench = useWorkbench(),
  mode = useWorkbenchMode(),
  panel = useAgentic()
const CodeDraftPanel = defineAsyncComponent(() => import('./CodeDraftPanel.vue'))
const allTabs: { id: PanelTab; label: TextKey; icon: string }[] = [
  { id: 'projects', label: 'panelProjects', icon: 'folder_open' },
  { id: 'bot', label: 'botDelegations', icon: 'sparkle' },
  { id: 'progress', label: 'panelProgress', icon: 'task_list_square_ltr' },
  { id: 'artifacts', label: 'panelArtifacts', icon: 'cube' },
  { id: 'files', label: 'panelFiles', icon: 'document' },
  { id: 'subagents', label: 'panelSubagents', icon: 'branch_fork' },
  { id: 'map', label: 'panelMap', icon: 'map' },
  { id: 'preview', label: 'panelPreview', icon: 'eye' },
]
const HOME_TABS: PanelTab[] = ['projects', 'bot', 'files', 'preview']
const home = computed(() => !workbench.workspace.path)
const tabs = computed(() =>
  allTabs.filter((item) => {
    if (mode.modelopsOpen) return !['projects', 'bot', 'map'].includes(item.id)
    if (home.value) return HOME_TABS.includes(item.id)
    if (item.id === 'projects') return false
    if (item.id === 'bot') return agent.isBotConversation
    return true
  }),
)
const documentLabel = computed<TextKey>(() =>
  panel.document === 'tasks' ? 'navJobs' : panel.document === 'map' ? 'panelMap'
    : panel.document === 'modelops' ? 'modelWorkshop' : panel.document,
)
const documentIcon = computed(() =>
  panel.document === 'phenotyping' ? 'data_area' : panel.document === 'overview' ? 'beaker' : panel.document === 'tasks' ? 'task_list_square_ltr' : 'map',
)
const conversationRuns = computed(() => new Set(agent.turns.map((run) => run.id)))
const artifacts = computed(() =>
  runState.artifacts.filter(
    (artifact) => typeof artifact.run_id === 'string' && conversationRuns.value.has(artifact.run_id),
  ),
)
const artifactsMounted = ref(false)
watch(
  () => panel.panelOpen && panel.tab === 'artifacts',
  (visible) => { if (visible) artifactsMounted.value = true },
  { immediate: true },
)
const children = computed(() =>
  runState.runs.filter((run) => run.parent_run_id && conversationRuns.value.has(run.parent_run_id)),
)
const plan = computed(() => {
  const run = agent.selected
  const state = run ? agent.transcripts.get(run.id)?.state : undefined
  return ((state?.plan as Record<string, unknown>) || run?.plan || {}) as Record<string, unknown>
})

// Tasks of every run in the conversation, refreshed as the transcripts change.
const tasks = ref<Task[]>([])
const taskSignature = computed(() => agent.turns.map(run =>
  `${run.id}:${run.status}:${runState.taskRevisions.get(run.id) ?? 0}`).join('|'))
const panelVisible = computed(() => panel.panelOpen && !mode.libraryOpen &&
  (!mode.modelopsOpen || panel.workshopContext))
const taskVisible = computed(() => panelVisible.value && ['progress', 'subagents'].includes(panel.tab))
const taskPages = new Map<string, Task[]>()
const taskVersions = new Map<string, string>()
const taskFacts = new Map<string, string>()
let timer: ReturnType<typeof setTimeout> | undefined
let taskRequest: AbortController | undefined
let taskDirty = false
let taskScope = ''
watch(taskVisible, (visible, prior) => { if (visible && !prior) taskFacts.clear() }, { flush: 'sync' })
async function loadTasks() {
  if (!taskVisible.value) return
  if (taskRequest) { taskDirty = true; return }
  const key = agent.historyScopeKey
  const scope = agent.conversationScope
  const expected = scope === 'home' ? runState.homeBinding : scope === 'modelops' ? runState.modelopsBinding
    : { workspace_id: runState.workspaceId, workspace_epoch: runState.workspaceEpoch }
  const facts = new Map(agent.turns.map(run => [run.id, `${run.status}:${runState.taskRevisions.get(run.id) ?? 0}`]))
  const ids = agent.turns.filter(run => !taskVersions.has(run.id) || facts.get(run.id) !== taskFacts.get(run.id) ||
    ['queued', 'running', 'waiting_job'].includes(run.status)).map(run => run.id)
  if (!ids.length) return
  const controller = new AbortController()
  taskRequest = controller
  taskDirty = false
  try {
    for (let start = 0; start < ids.length; start += 100) {
      const batch = ids.slice(start, start + 100)
      const page = unwrap(await api().POST('/api/v1/agent/tasks/batch', {
        headers: scopeHeader(scope), signal: controller.signal,
        body: { run_ids: batch, versions: Object.fromEntries(batch.filter(id => taskVersions.has(id)).map(id => [id, taskVersions.get(id)!])) },
      }))
      if (controller.signal.aborted || key !== agent.historyScopeKey ||
        (expected.workspace_id && page.workspace_id !== expected.workspace_id) ||
        (expected.workspace_epoch && page.workspace_epoch !== expected.workspace_epoch)) return
      for (const item of page.runs) {
        taskVersions.set(item.run_id, item.version)
        taskFacts.set(item.run_id, facts.get(item.run_id) ?? '')
        if (item.changed && item.tasks) taskPages.set(item.run_id, item.tasks)
      }
      tasks.value = agent.turns.flatMap(run => taskPages.get(run.id) ?? [])
    }
  } catch (error) {
    if (!controller.signal.aborted && key === agent.historyScopeKey) throw error
  } finally {
    if (taskRequest === controller) taskRequest = undefined
    if (key === agent.historyScopeKey && taskVisible.value &&
      (taskDirty || agent.turns.some(run => ['queued', 'running', 'waiting_job'].includes(run.status))))
      timer = setTimeout(() => void workbench.perform(loadTasks), taskDirty ? 100 : 1000)
  }
}
watch(
  [taskSignature, taskVisible, () => agent.historyScopeKey],
  () => {
    clearTimeout(timer)
    if (taskScope !== agent.historyScopeKey) {
      taskScope = agent.historyScopeKey
      taskRequest?.abort()
      taskRequest = undefined
      taskPages.clear(); taskVersions.clear(); taskFacts.clear()
      tasks.value = []
    }
    if (!taskVisible.value || !agent.turns.length) { taskRequest?.abort(); return }
    tasks.value = agent.turns.flatMap(run => taskPages.get(run.id) ?? [])
    timer = setTimeout(() => void workbench.perform(loadTasks), 250)
  },
  { immediate: true },
)
onBeforeUnmount(() => { clearTimeout(timer); taskRequest?.abort() })
const topTasks = computed(() => tasks.value.filter((task) => !task.parent_task_id))
const childTasks = (id: string) => tasks.value.filter((task) => task.parent_task_id === id)
const selectedTask = computed(() =>
  panel.selectedTask ? tasks.value.find((task) => task.id === panel.selectedTask!.id) : undefined,
)
const elapsed = (task: Task) => {
  if (!task.started_at) return ''
  const end = task.finished_at ? Date.parse(task.finished_at) : Date.now()
  const seconds = (end - Date.parse(task.started_at)) / 1000
  return seconds < 60 ? `${seconds.toFixed(1)} s` : `${Math.round(seconds / 60)} min`
}

// Files: user attachments of this conversation plus generated artifact files.
const files = ref<components['schemas']['AttachmentView'][]>([])
watch(
  [() => agent.historyScopeKey, () => panel.tab, () => agent.turns.length, panelVisible],
  (_, __, onCleanup) => {
    let active = true
    onCleanup(() => { active = false })
    if (!panelVisible.value || (panel.tab !== 'files' && panel.tab !== 'preview')) return
    if (!agent.conversationId) return void (files.value = [])
    void workbench.perform(async () => {
      const result = unwrap(
        await api().GET('/api/v1/agent/attachments', {
          headers: scopeHeader(agent.conversationScope),
          params: { query: { conversation_id: agent.conversationId } },
        }),
      )
      if (active) files.value = result
    })
  },
  { immediate: true },
)
const previewWeb = computed(() => panel.preview?.kind === 'web' && conversationRuns.value.has(panel.preview.runId)
  ? { ...panel.preview, sources: webSources(agent.transcript(panel.preview.runId).blocks) }
  : null)
const previewCodeDraft = computed(() => {
  const target = panel.preview
  const projectPath = workbench.workspace.path
  if (target?.kind !== 'code-draft' || !projectPath || target.conversationId !== agent.conversationId) return null
  return { ...target, key: JSON.stringify([projectPath, target.conversationId, target.path]) }
})
const previewCodeVersion = computed(() => {
  const target = previewCodeDraft.value
  if (!target) return ''
  const turns = agent.turns
  for (let i = turns.length - 1; i >= 0; i--) {
    const blocks = agent.transcripts.get(turns[i].id)?.blocks
    if (!blocks) continue
    for (let j = blocks.length - 1; j >= 0; j--) {
      const block = blocks[j]
      if (block.kind === 'code-change' && codeChangeDraftPath(block.content) === target.path)
        return block.content.contentHash
    }
  }
  return ''
})
const previewAttachment = ref<components['schemas']['AttachmentView'] | null>(null)
const previewArtifact = computed(() => {
  const target = panel.preview
  return target?.kind === 'artifact'
    ? runState.artifacts.find((item) => item.id === target.id)
    : undefined
})
watch(
  () => panel.preview,
  (target, _, onCleanup) => {
    let active = true
    onCleanup(() => { active = false })
    previewAttachment.value = null
    if (target?.kind === 'attachment')
      void workbench.perform(async () => {
        const attachment = unwrap(
          await api().GET('/api/v1/agent/attachments/{attachment_id}', {
            headers: scopeHeader(target.scope),
            params: { path: { attachment_id: target.id } },
          }),
        )
        if (active) previewAttachment.value = attachment
      })
  },
  { immediate: true },
)
const size = (bytes: number) =>
  bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : bytes >= 1024 ? `${(bytes / 1024).toFixed(1)} KB` : `${bytes} B`
const statusKey: Record<string, TextKey> = {
  running: 'running',
  awaiting_approval: 'waiting_approval',
  succeeded: 'completed',
  failed: 'failed',
  cancelled: 'cancelled',
}
const jobStates = computed(() => new Map(workbench.jobs.map((job) => [job.id, job.state])))
function taskState(task: Task) {
  return (task.job_id && jobStates.value.get(task.job_id)) || task.status
}
function taskStateLabel(task: Task) {
  const state = taskState(task)
  if (task.job_id && !jobStates.value.has(task.job_id) && task.status === 'succeeded')
    return t('toolAccepted')
  return t(statusKey[state] || state as TextKey)
}
</script>
<template>
  <aside class="context-panel" :class="{ maximized: panel.panelMaximized }" :aria-label="t('contextPanel')">
    <header class="panel-tabs">
      <div role="tablist" class="tablist">
        <button v-for="item in tabs" :key="item.id" role="tab" :aria-selected="panel.tab === item.id" :class="{ active: panel.tab === item.id }" :title="t(item.label)" @click="item.id === 'map' ? panel.showDocument(panel.document) : panel.show(item.id)">
          <Icon :name="item.id === 'map' ? documentIcon : item.icon" :size="15" /><span>{{ t(item.id === 'map' ? documentLabel : item.label) }}</span>
        </button>
      </div>
      <span class="spacer" />
      <button class="agent-icon-button small" :aria-label="t(panel.panelMaximized ? 'restorePanel' : 'maximizePanel')" :title="t(panel.panelMaximized ? 'restorePanel' : 'maximizePanel')" @click="panel.panelMaximized = !panel.panelMaximized"><Icon :name="panel.panelMaximized ? 'arrow_minimize' : 'arrow_maximize'" :size="14" /></button>
      <button class="agent-icon-button small" :aria-label="t('closePanel')" :title="t('closePanel')" @click="panel.togglePanel()"><Icon name="dismiss" :size="14" /></button>
    </header>
    <div class="panel-body">
      <section v-if="home" v-show="panel.tab === 'projects'" class="panel-view projects-view">
        <ProjectLauncher />
      </section>
      <section v-show="panel.tab === 'bot'" class="panel-view bot-panel-view">
        <div class="bot-panel-head">
          <strong>{{ t('botDelegations') }}</strong>
          <button type="button" class="agent-icon-button small" :title="t('refresh')" :aria-label="t('refresh')" @click="workbench.perform(() => bot.loadDelegations())">
            <Icon name="arrow_sync" :size="14" />
          </button>
        </div>
        <ul v-if="bot.delegations.length" class="subagent-list">
          <li v-for="del in bot.delegations" :key="del.id" class="subagent-card bot-delegation-card">
            <header>
              <Icon :name="del.target_kind === 'modelops' ? 'brain_circuit' : 'folder_open'" :size="14" />
              <span class="subagent-prompt">{{ del.project_name || t('botTargetCv') }}</span>
              <span class="status-tag" :class="del.status">{{ t((statusKey[del.status] || del.status) as TextKey) }}</span>
            </header>
            <p>{{ del.title || del.summary || del.goal }}</p>
            <div class="bot-delegation-actions">
              <button
                type="button"
                class="button small primary"
                @click="workbench.perform(() => bot.openDelegation(del))"
              >
                <Icon name="chat" :size="13" />{{ t('openConversation') }}
              </button>
              <button
                v-if="['queued', 'running', 'waiting_job', 'waiting_approval', 'waiting_input'].includes(del.status)"
                type="button"
                class="button small"
                @click="workbench.perform(() => bot.cancelDelegation(del.id))"
              >
                {{ t('cancel') }}
              </button>
            </div>
          </li>
        </ul>
        <div v-else class="panel-empty compact"><Icon name="branch_fork" :size="20" /><span>{{ t('botEmptyDelegations') }}</span></div>

        <div class="bot-panel-head">
          <strong>{{ t('botSchedules') }}</strong>
          <button type="button" class="agent-icon-button small" :title="t('botNewSchedule')" :aria-label="t('botNewSchedule')" @click="settings.show('bot')">
            <Icon name="add" :size="14" />
          </button>
        </div>
        <ul v-if="bot.schedules.length" class="subagent-list">
          <li v-for="sched in bot.schedules" :key="sched.id" class="subagent-card">
            <header>
              <Icon name="calendar_ltr" :size="14" />
              <span class="subagent-prompt">{{ sched.title }}</span>
              <span class="status-tag">{{ t(sched.enabled ? 'libraryEnabled' : 'libraryDisabled') }}</span>
            </header>
            <p v-if="sched.next_run_at">{{ t('botScheduleNext') }} {{ new Date(sched.next_run_at).toLocaleString('zh-CN') }}</p>
          </li>
        </ul>
        <div v-else class="panel-empty compact"><Icon name="calendar_ltr" :size="20" /><span>{{ t('botEmptySchedules') }}</span></div>
      </section>
      <section v-show="panel.tab === 'progress'" class="panel-view">
        <TaskDetail v-if="selectedTask" :task="selectedTask" @close="panel.selectedTask = null" />
        <template v-else>
          <AgentPlan v-if="Array.isArray(plan.items) && plan.items.length" :plan="plan" />
          <ol v-if="topTasks.length" class="task-list">
            <li v-for="task in topTasks" :key="task.id">
              <button class="ag-task" :class="task.status" :data-task="task.id" @click="panel.openTask(task.run_id, task.id)">
                <span class="task-state" :class="taskState(task)"><span v-if="['running', 'queued'].includes(taskState(task))" class="spinner small" /><Icon v-else :name="taskState(task) === 'succeeded' ? 'checkmark' : taskState(task) === 'cancelled' ? 'dismiss' : taskState(task) === 'awaiting_approval' ? 'pause' : 'error_circle'" :size="12" /></span>
                <span class="task-name">{{ task.kind === 'subagent' ? task.title || t('agentToolDelegate') : toolLabel(task.tool_name, task.input) }}</span>
                <span class="task-time">{{ task.job_id ? taskStateLabel(task) : elapsed(task) }}</span>
              </button>
              <ol v-if="childTasks(task.id).length" class="task-children">
                <li v-for="child in childTasks(task.id)" :key="child.id">
                  <button class="ag-task" :class="child.status" @click="panel.openTask(child.run_id, child.id)">
                    <span class="task-state" :class="taskState(child)"><span v-if="['running', 'queued'].includes(taskState(child))" class="spinner small" /><Icon v-else :name="taskState(child) === 'succeeded' ? 'checkmark' : 'error_circle'" :size="12" /></span>
                    <span class="task-name">{{ child.kind === 'subagent' ? child.title : toolLabel(child.tool_name, child.input) }}</span>
                    <span class="task-time">{{ child.job_id ? taskStateLabel(child) : elapsed(child) }}</span>
                  </button>
                </li>
              </ol>
            </li>
          </ol>
          <div v-else-if="!(Array.isArray(plan.items) && plan.items.length)" class="panel-empty"><Icon name="task_list_square_ltr" :size="22" /><span>{{ t('emptyTaskRecords') }}</span></div>
        </template>
      </section>
      <section v-if="artifactsMounted" v-show="panel.tab === 'artifacts'" class="panel-view">
        <AgentArtifact v-for="artifact in artifacts" :key="String(artifact.id)" :artifact="artifact" />
        <div v-if="!artifacts.length" class="panel-empty"><Icon name="cube" :size="22" /><span>{{ t('emptyArtifacts') }}</span></div>
      </section>
      <section v-show="panel.tab === 'files'" class="panel-view">
        <ul v-if="files.length" class="ag-files">
          <li v-for="file in files" :key="file.id">
            <button class="file-row" @click="panel.openPreview({ kind: 'attachment', id: file.id, scope: agent.conversationScope || undefined })">
              <Icon :name="file.kind === 'image' || file.kind === 'raster' ? 'image' : file.kind === 'shapefile' || file.kind === 'geojson' || file.kind === 'vector' ? 'shapes' : 'document'" :size="16" />
              <span class="ag-file-name">{{ file.name }}</span>
              <span class="file-meta">{{ file.summary || size(file.size_bytes) }}</span>
            </button>
          </li>
        </ul>
        <div v-else class="panel-empty"><Icon name="document" :size="22" /><span>{{ t('emptyFiles') }}</span></div>
      </section>
      <section v-show="panel.tab === 'subagents'" class="panel-view">
        <ul v-if="children.length" class="subagent-list">
          <li v-for="run in children" :key="run.id" class="subagent-card">
            <header><Icon name="branch_fork" :size="14" /><span class="subagent-prompt">{{ run.prompt }}</span><span class="status-tag" :class="run.status">{{ t(run.status as TextKey) }}</span></header>
            <p v-if="run.message">{{ run.message }}</p>
            <ol v-if="tasks.some((task) => task.run_id === run.id)" class="task-children">
              <li v-for="task in tasks.filter((item) => item.run_id === run.id)" :key="task.id">
                <button class="ag-task" :class="taskState(task)" @click="panel.openTask(task.run_id, task.id)"><span class="task-name">{{ toolLabel(task.tool_name, task.input) }}</span><span class="task-time">{{ taskStateLabel(task) }}</span></button>
              </li>
            </ol>
          </li>
        </ul>
        <div v-else class="panel-empty"><Icon name="branch_fork" :size="22" /><span>{{ t('emptySubagents') }}</span></div>
      </section>
      <section v-show="panel.tab === 'map'" class="panel-view map-view">
        <div id="agentic-map-slot" class="map-slot" />
      </section>
      <section v-show="panel.tab === 'preview'" class="panel-view" tabindex="0" :aria-label="t('preview')">
        <CodeDraftPanel v-if="previewCodeDraft" :key="previewCodeDraft.key"
          :path="previewCodeDraft.path" :conversation-id="previewCodeDraft.conversationId" :draft-key="previewCodeDraft.key"
          :published-version="previewCodeVersion" />
        <WebSourceList v-else-if="previewWeb && panel.tab === 'preview'" :key="previewWeb.runId"
          :sources="previewWeb.sources" :selected="previewWeb.selected" @close="panel.preview = null; panel.togglePanel()" />
        <template v-else-if="previewAttachment">
          <header class="preview-head"><strong>{{ previewAttachment.name }}</strong><span class="muted">{{ size(previewAttachment.size_bytes) }}</span></header>
          <AttachmentPreview :key="previewAttachment.id" :item="previewAttachment" :scope="panel.preview?.kind === 'attachment' ? panel.preview.scope : undefined" />
          <details><summary>{{ t('details') }}</summary><dl class="task-facts">
            <template v-for="(value, key) in previewAttachment.metadata" :key="key">
              <dt>{{ key }}</dt><dd>{{ typeof value === 'object' ? JSON.stringify(value) : value }}</dd>
            </template>
            <template v-if="(previewAttachment.members?.length || 0) > 1"><dt>files</dt><dd>{{ (previewAttachment.members || []).map((m) => m.name).join(', ') }}</dd></template>
          </dl></details>
        </template>
        <OfficeArtifact v-else-if="previewArtifact && /\.(docx|xlsx|pdf)$/i.test(String(previewArtifact.path_rel || previewArtifact.name || ''))" :artifact="previewArtifact" preview />
        <AgentArtifact v-else-if="previewArtifact" :artifact="previewArtifact" />
        <div v-else class="panel-empty"><Icon name="eye" :size="22" /><span>{{ t('emptyPreview') }}</span></div>
      </section>
    </div>
  </aside>
</template>
