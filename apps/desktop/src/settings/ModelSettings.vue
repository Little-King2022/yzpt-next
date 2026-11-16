<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import YSelect from '../ui/YSelect.vue'
import YSwitch from '../ui/YSwitch.vue'
import YSegmented from '../ui/YSegmented.vue'
import YNumber from '../ui/YNumber.vue'

const agent = useAgent(),
  workbench = useWorkbench()
type Config = components['schemas']['AgentModelConfig']
const editing = ref<Config | null>(null)
const form = computed(() => editing.value!)
const saving = ref(false)
const speech = ref<components['schemas']['AsrStatus'] | null>(null)
const dirty = computed(
  () => !!editing.value && JSON.stringify(editing.value) !== JSON.stringify(agent.config?.config),
)
watch(
  () => agent.config,
  (config) => {
    if (config && !dirty.value) editing.value = { ...config.config }
  },
  { immediate: true },
)
onMounted(() => {
  void api()
    .GET('/api/v1/asr/status')
    .then((result) => (speech.value = unwrap(result)))
    .catch(() => (speech.value = null))
})
async function save() {
  if (!editing.value || saving.value || !dirty.value) return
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
const providers = computed(() => [
  { value: 'openai-compatible', label: t('providerCompatible') },
  { value: 'openai', label: t('providerOpenAI') },
])
const efforts = computed(() =>
  (
    [
      ['default', 'effortDefault'],
      ['off', 'effortOff'],
      ['low', 'effortLow'],
      ['medium', 'effortMedium'],
      ['high', 'effortHigh'],
    ] as const
  ).map(([value, label]) => ({ value, label: t(label) })),
)
</script>
<template>
  <form
    v-if="editing"
    class="settings-form"
    :aria-label="t('modelConfiguration')"
    @submit.prevent="save"
    @keydown.ctrl.s.prevent="save"
  >
    <h3>{{ t('settingsConnection') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('modelProvider') }}</span>
        <YSelect
          v-model="form.provider"
          :options="providers"
          :aria-label="t('modelProvider')"
          width="100%"
          class="control"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('modelId') }}</span>
        <el-input v-model="form.model_id" class="control" :aria-label="t('modelId')" />
      </div>
      <div class="settings-row">
        <span>{{ t('serviceAddress') }}</span>
        <el-input
          v-model="form.base_url"
          class="control"
          :aria-label="t('serviceAddress')"
          placeholder="https://api.example.com/v1"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('credentialReference') }}</span>
        <span class="control with-status">
          <el-input
            v-model="form.credential_ref"
            :aria-label="t('credentialReference')"
            placeholder="YZPT_AGENT_API_KEY"
          />
          <span class="status-pill" :class="{ ok: agent.config?.credential_available }">{{
            agent.config?.credential_available
              ? t('credentialAvailable')
              : t('credentialUnavailable')
          }}</span>
        </span>
      </div>
    </div>
    <h3>{{ t('settingsCapabilities') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('supportsVision') }}</span>
        <YSwitch v-model="form.supports_vision" :aria-label="t('supportsVision')" />
      </div>
      <div class="settings-row">
        <span>{{ t('reasoningEffortSupported') }}</span>
        <YSwitch
          v-model="form.reasoning_effort_supported"
          :aria-label="t('reasoningEffortSupported')"
        />
      </div>
      <div v-if="form.reasoning_effort_supported" class="settings-row">
        <span>{{ t('reasoningEffort') }}</span>
        <YSegmented
          v-model="form.reasoning_effort"
          :options="efforts"
          :aria-label="t('reasoningEffort')"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('showReasoning') }}</span>
        <YSwitch v-model="form.show_reasoning" :aria-label="t('showReasoning')" />
      </div>
    </div>
    <h3>{{ t('agentContextAndBudget') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('agentContextWindow') }}</span>
        <YNumber
          v-model="form.context_window"
          :min="8192"
          :max="2000000"
          :step="1000"
          :aria-label="t('agentContextWindow')"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('agentCompactionThreshold') }}</span>
        <YNumber
          v-model="form.compaction_threshold"
          :min="0.2"
          :max="0.85"
          :step="0.05"
          :precision="2"
          :aria-label="t('agentCompactionThreshold')"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('agentRequestBudget') }}</span>
        <YNumber
          v-model="form.max_requests"
          :min="1"
          :max="1000"
          :aria-label="t('agentRequestBudget')"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('agentToolBudget') }}</span>
        <YNumber
          v-model="form.max_tool_calls"
          :min="1"
          :max="4096"
          :aria-label="t('agentToolBudget')"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('agentTokenBudget') }}</span>
        <YNumber
          v-model="form.max_tokens"
          :min="1000"
          :max="100000000"
          :step="100000"
          :aria-label="t('agentTokenBudget')"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('agentTimeBudget') }}</span>
        <YNumber
          v-model="form.max_runtime_seconds"
          :min="5"
          :max="86400"
          :step="60"
          unit="s"
          :aria-label="t('agentTimeBudget')"
        />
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
    <footer class="settings-footer">
      <span class="spacer" />
      <button class="button" type="button" :disabled="!dirty" @click="revert">
        {{ t('cancel') }}
      </button>
      <button class="button primary" type="submit" :disabled="!dirty || saving">
        <span v-if="saving" class="spinner small" />{{ t('save') }}
      </button>
    </footer>
  </form>
</template>
