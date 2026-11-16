<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import MemoryManager from './MemoryManager.vue'
import SettingsPage from '../settings/SettingsPage.vue'
import { useAgentic } from './workspace'

const agent = useAgent(),
  workbench = useWorkbench(),
  panel = useAgentic()
type Config = components['schemas']['AgentModelConfig']
const editing = ref<Config | null>(null)
const form = computed(() => editing.value!)
const pane = computed(() => panel.settingsTab)
const saving = ref(false)
const speech = ref<components['schemas']['AsrStatus'] | null>(null)
watch(
  () => [panel.settingsOpen, agent.config] as const,
  ([open]) => {
    if (open && agent.config) editing.value = { ...agent.config.config }
    if (open)
      void api()
        .GET('/api/v1/asr/status')
        .then((result) => (speech.value = unwrap(result)))
        .catch(() => (speech.value = null))
  },
  { immediate: true },
)
const dirty = computed(
  () => !!editing.value && JSON.stringify(editing.value) !== JSON.stringify(agent.config?.config),
)
async function save() {
  if (!editing.value || saving.value) return
  saving.value = true
  try {
    await workbench.perform(() => agent.saveConfig(editing.value!))
  } finally {
    saving.value = false
  }
}
function revert() {
  editing.value = agent.config ? { ...agent.config.config } : null
}
const pages: { id: 'model' | 'memory' | 'general'; label: TextKey; icon: string }[] = [
  { id: 'model', label: 'settingsModel', icon: 'sparkle' },
  { id: 'memory', label: 'agenticMemory', icon: 'brain_circuit' },
  { id: 'general', label: 'settingsGeneral', icon: 'settings' },
]
const efforts = [
  { value: 'default', label: 'effortDefault' },
  { value: 'off', label: 'effortOff' },
  { value: 'low', label: 'effortLow' },
  { value: 'medium', label: 'effortMedium' },
  { value: 'high', label: 'effortHigh' },
] as const
const effortOptions = computed(() => efforts.map((item) => ({ value: item.value, label: t(item.label) })))
</script>
<template>
  <el-dialog
    v-model="panel.settingsOpen"
    class="agentic-settings"
    width="min(960px, calc(100vw - 64px))"
    top="6vh"
    :show-close="false"
    append-to-body
    :aria-label="t('settings')"
  >
    <div class="settings-shell">
      <nav class="settings-nav" role="tablist" :aria-label="t('settings')">
        <strong class="settings-title">{{ t('settings') }}</strong>
        <button
          v-for="item in pages"
          :key="item.id"
          role="tab"
          :aria-selected="pane === item.id"
          :class="{ active: pane === item.id }"
          @click="panel.settingsTab = item.id"
        >
          <Icon :name="item.icon" :size="16" />{{ t(item.label) }}
        </button>
      </nav>
      <section class="settings-page">
        <header class="settings-head">
          <h2>{{ t(pages.find((item) => item.id === pane)!.label) }}</h2>
          <button class="agent-icon-button" :aria-label="t('close')" :title="t('close')" @click="panel.settingsOpen = false">
            <Icon name="dismiss" :size="16" />
          </button>
        </header>
        <div class="settings-scroll">
          <form v-if="pane === 'model' && editing" class="settings-form" :aria-label="t('modelConfiguration')" @submit.prevent="save">
            <h3>{{ t('settingsConnection') }}</h3>
            <div class="settings-group">
              <div class="settings-row">
                <span>{{ t('modelProvider') }}</span>
                <el-select v-model="form.provider" class="control" :aria-label="t('modelProvider')">
                  <el-option value="openai-compatible" :label="t('providerCompatible')" />
                  <el-option value="openai" :label="t('providerOpenAI')" />
                </el-select>
              </div>
              <div class="settings-row">
                <span>{{ t('modelId') }}</span>
                <el-input v-model="form.model_id" class="control" :aria-label="t('modelId')" />
              </div>
              <div class="settings-row">
                <span>{{ t('serviceAddress') }}</span>
                <el-input v-model="form.base_url" class="control" :aria-label="t('serviceAddress')" placeholder="https://api.example.com/v1" />
              </div>
              <div class="settings-row">
                <span>{{ t('credentialReference') }}</span>
                <span class="control with-status">
                  <el-input v-model="form.credential_ref" :aria-label="t('credentialReference')" placeholder="YZPT_AGENT_API_KEY" />
                  <span class="status-pill" :class="{ ok: agent.config?.credential_available }">{{
                    agent.config?.credential_available ? t('credentialAvailable') : t('credentialUnavailable')
                  }}</span>
                </span>
              </div>
            </div>
            <h3>{{ t('settingsCapabilities') }}</h3>
            <div class="settings-group">
              <div class="settings-row">
                <span>{{ t('supportsVision') }}</span>
                <el-switch v-model="form.supports_vision" :aria-label="t('supportsVision')" />
              </div>
              <div class="settings-row">
                <span>{{ t('reasoningEffortSupported') }}</span>
                <el-switch v-model="form.reasoning_effort_supported" :aria-label="t('reasoningEffortSupported')" />
              </div>
              <div v-if="form.reasoning_effort_supported" class="settings-row">
                <span>{{ t('reasoningEffort') }}</span>
                <el-segmented v-model="form.reasoning_effort" :options="effortOptions" />
              </div>
              <div class="settings-row">
                <span>{{ t('showReasoning') }}</span>
                <el-switch v-model="form.show_reasoning" :aria-label="t('showReasoning')" />
              </div>
            </div>
            <h3>{{ t('agentContextAndBudget') }}</h3>
            <div class="settings-group">
              <div class="settings-row">
                <span>{{ t('agentContextWindow') }}</span>
                <el-input-number v-model="form.context_window" :min="8192" :max="2000000" :step="1000" controls-position="right" />
              </div>
              <div class="settings-row">
                <span>{{ t('agentCompactionThreshold') }}</span>
                <el-input-number v-model="form.compaction_threshold" :min="0.2" :max="0.85" :step="0.05" :precision="2" controls-position="right" />
              </div>
              <div class="settings-row">
                <span>{{ t('agentRequestBudget') }}</span>
                <el-input-number v-model="form.max_requests" :min="1" :max="1000" controls-position="right" />
              </div>
              <div class="settings-row">
                <span>{{ t('agentToolBudget') }}</span>
                <el-input-number v-model="form.max_tool_calls" :min="1" :max="4096" controls-position="right" />
              </div>
              <div class="settings-row">
                <span>{{ t('agentTokenBudget') }}</span>
                <el-input-number v-model="form.max_tokens" :min="1000" :max="100000000" :step="100000" controls-position="right" />
              </div>
              <div class="settings-row">
                <span>{{ t('agentTimeBudget') }}</span>
                <el-input-number v-model="form.max_runtime_seconds" :min="5" :max="86400" :step="60" controls-position="right" />
              </div>
            </div>
            <h3>{{ t('voiceInput') }}</h3>
            <div class="settings-group">
              <div class="settings-row">
                <span>{{ t('speechModel') }}</span>
                <span class="status-pill" :class="{ ok: speech?.available }">{{
                  speech?.available ? speech.model : speech?.reason || t('speechUnavailable')
                }}</span>
              </div>
            </div>
          </form>
          <MemoryManager v-else-if="pane === 'memory'" />
          <SettingsPage v-else-if="pane === 'general'" />
        </div>
        <footer v-if="pane === 'model'" class="settings-footer">
          <span class="spacer" />
          <button class="button" type="button" :disabled="!dirty" @click="revert">{{ t('cancel') }}</button>
          <button class="button primary" type="button" :disabled="!dirty || saving" @click="save">
            <span v-if="saving" class="spinner small" />{{ t('save') }}
          </button>
        </footer>
      </section>
    </div>
  </el-dialog>
</template>
