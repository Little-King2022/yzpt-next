<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import AgentConversation from '../agent/components/AgentConversation.vue'
import type { components } from '../api/schema'
import { useRuns } from '../stores/runs'
import Icon from '../app/Icon.vue'
import { useWorkbenchMode } from '../stores/mode'
import '../agent/agent.css'
const agent = useAgent(),
  workbench = useWorkbench()
const configurationOpen = ref(false),
  editing = ref<components['schemas']['AgentModelConfig'] | null>(null)
const ordered = computed(() => agent.sessions)
watch(
  () => [workbench.workspace.path, workbench.connected] as const,
  async ([path, connected], previous) => {
    if (!previous || path !== previous[0]) await agent.reset()
    if (!path || !connected) {
      useRuns().stop()
      return
    }
    await workbench.perform(agent.refresh)
  },
  { immediate: true },
)
onUnmounted(() => useRuns().stop())
function configure() {
  if (agent.config) editing.value = { ...agent.config.config }
  configurationOpen.value = true
}
async function saveConfig() {
  if (!editing.value) return
  await agent.saveConfig(editing.value)
  configurationOpen.value = false
}
function saveModel() {
  void workbench.perform(saveConfig)
}
function selectHistory(event: Event) {
  const run = ordered.value.find((item) => item.id === (event.target as HTMLSelectElement).value)
  if (run) void workbench.perform(() => agent.select(run))
}
</script>
<template>
  <section class="agent-workbench">
    <aside class="agent-navigation">
      <header>
        <div class="workspace-brand">
          <Icon name="leaf_two" :size="22" /><strong>{{ t('agentWorkspace') }}</strong>
        </div>
        <button class="new-task-button" @click="agent.newTask">
          <Icon name="add" :size="17" />{{ t('newTask') }}<span class="spacer" /><Icon
            name="edit"
            :size="15"
          />
        </button>
      </header>
      <span class="history-caption">{{ t('agentRecentTasks') }}</span>
      <div class="agent-history">
        <span v-if="!ordered.length" class="muted">{{ t('emptyRuns') }}</span>
        <button
          v-for="run in ordered"
          :key="run.id"
          class="run-entry"
          :class="{ selected: run.id === agent.selectedId }"
          @click="workbench.perform(() => agent.select(run))"
        >
          <strong>{{ agent.title(run) }}</strong
          ><span class="status-tag" :class="run.status">{{ t(run.status as TextKey) }}</span>
        </button>
      </div>
      <button class="model-button" @click="useWorkbenchMode().libraryOpen = true">
        <Icon name="apps" :size="17" /><span>{{ t('toolLibrary') }}</span>
      </button>
      <button class="model-button" :aria-label="t('modelConfiguration')" @click="configure">
        <Icon name="settings" :size="17" /><span>{{ t('agentModelSettings') }}</span
        ><span class="spacer" /><span
          class="connection-dot"
          :class="{ ready: agent.config?.configured }"
        />
      </button>
    </aside>
    <div class="agent-main">
      <div class="compact-actions">
        <button class="button small" @click="useWorkbenchMode().libraryOpen = true">
          {{ t('toolLibrary') }}
        </button>
        <button class="button small" @click="agent.newTask">{{ t('newTask') }}</button
        ><select :value="agent.selectedId" :aria-label="t('agentTasks')" @change="selectHistory">
          <option value="" disabled>{{ t('agentTasks') }}</option>
          <option v-for="run in ordered" :key="run.id" :value="run.id">
            {{ agent.title(run) }}
          </option></select
        ><button class="button small" @click="configure">{{ t('modelConfiguration') }}</button>
      </div>
      <AgentConversation />
    </div>
    <el-dialog
      v-model="configurationOpen"
      class="agent-dialog"
      :title="t('modelConfiguration')"
      width="480px"
      append-to-body
    >
      <el-form v-if="editing" label-position="top" @submit.prevent="saveModel">
        <el-form-item :label="t('modelProvider')"
          ><el-select v-model="editing!.provider"
            ><el-option value="openai-compatible" :label="t('providerCompatible')" /><el-option
              value="openai"
              :label="t('providerOpenAI')" /></el-select
        ></el-form-item>
        <el-form-item :label="t('modelId')"><el-input v-model="editing!.model_id" /></el-form-item>
        <el-form-item :label="t('serviceAddress')"
          ><el-input v-model="editing!.base_url" placeholder="https://api.example.com/v1"
        /></el-form-item>
        <el-form-item :label="t('credentialReference')"
          ><el-input v-model="editing!.credential_ref" placeholder="YZPT_AGENT_API_KEY"
        /></el-form-item>
        <details class="model-limits">
          <summary>{{ t('agentContextAndBudget') }}</summary>
          <el-form-item :label="t('agentContextWindow')"
            ><el-input-number
              v-model="editing!.context_window"
              :min="8192"
              :max="2000000"
              :step="1000"
          /></el-form-item>
          <el-form-item :label="t('agentCompactionThreshold')"
            ><el-input-number
              v-model="editing!.compaction_threshold"
              :min="0.2"
              :max="0.85"
              :step="0.05"
              :precision="2"
          /></el-form-item>
          <el-form-item :label="t('agentRequestBudget')"
            ><el-input-number v-model="editing!.max_requests" :min="1" :max="1000"
          /></el-form-item>
          <el-form-item :label="t('agentToolBudget')"
            ><el-input-number v-model="editing!.max_tool_calls" :min="1" :max="4096"
          /></el-form-item>
          <el-form-item :label="t('agentTokenBudget')"
            ><el-input-number
              v-model="editing!.max_tokens"
              :min="1000"
              :max="100000000"
              :step="100000"
          /></el-form-item>
          <el-form-item :label="t('agentTimeBudget')"
            ><el-input-number
              v-model="editing!.max_runtime_seconds"
              :min="5"
              :max="86400"
              :step="60"
          /></el-form-item>
        </details>
        <span class="status-tag">{{
          agent.config?.credential_available ? t('credentialAvailable') : t('credentialUnavailable')
        }}</span>
      </el-form>
      <template #footer
        ><button class="button" @click="configurationOpen = false">{{ t('cancel') }}</button
        ><button class="button primary" @click="saveModel">
          {{ t('save') }}
        </button></template
      >
    </el-dialog>
  </section>
</template>
<style scoped>
.model-limits {
  margin: 12px 0;
}
.model-limits summary {
  cursor: pointer;
  margin-bottom: 12px;
  color: var(--yz-text-secondary);
}
.agent-workbench {
  display: flex;
  min-height: 0;
}
.agent-navigation {
  display: flex;
  flex-direction: column;
  flex: none;
  width: 220px;
  border-right: 1px solid color-mix(in srgb, var(--yz-border) 65%, transparent);
  background: var(--agent-rail);
  padding: 22px 12px 12px;
  gap: 10px;
}
.agent-navigation header {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 24px;
  justify-content: space-between;
}
.workspace-brand {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 0 10px;
  align-self: flex-start;
}
.workspace-brand .icon {
  color: var(--yz-accent);
}
.workspace-brand strong {
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.02em;
}
.new-task-button {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 10px 12px;
  border: 1px solid var(--yz-border);
  background: var(--yz-panel);
  border-radius: 9px;
  cursor: pointer;
}
.new-task-button:hover {
  border-color: var(--yz-border-strong);
  box-shadow: 0 2px 6px color-mix(in srgb, var(--yz-text) 5%, transparent);
}
.history-caption {
  color: var(--yz-faint);
  font-size: 10px;
  padding: 18px 12px 3px;
  letter-spacing: 0.05em;
}
.agent-history {
  flex: 1;
  min-height: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.run-entry {
  padding: 12px;
  text-align: left;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  background: transparent;
  border: 0;
  border-radius: 9px;
  cursor: pointer;
}
.run-entry strong {
  font-size: 12px;
  font-weight: 400;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.run-entry:hover {
  background: var(--yz-hover);
}
.run-entry.selected {
  background: var(--yz-hover);
}
.model-button {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 9px;
  background: transparent;
  border: 0;
  padding: 12px;
  cursor: pointer;
  border-radius: 8px;
  color: var(--yz-muted);
  font-size: 12px;
}
.model-button:hover {
  background: var(--yz-hover);
}
.connection-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--yz-faint);
}
.connection-dot.ready {
  background: var(--yz-accent);
}
.agent-main {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}
.compact-actions {
  display: none;
  padding: 8px;
  gap: 6px;
  border-bottom: 1px solid var(--yz-border);
}
.compact-actions select {
  flex: 1;
  min-width: 0;
  background: var(--yz-panel);
  color: var(--yz-text);
  border: 1px solid var(--yz-border);
}
@media (max-width: 1200px) {
  .agent-navigation {
    display: none;
  }
  .compact-actions {
    display: flex;
  }
}
@media (min-width: 1201px) and (max-width: 1450px) {
  .agent-navigation {
    width: 180px;
    padding-left: 8px;
    padding-right: 8px;
  }
}
</style>
