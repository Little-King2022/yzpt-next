<script setup lang="ts">
import type { components } from '../api/schema'
import { t, type TextKey } from '../app/i18n'
import YSwitch from '../ui/YSwitch.vue'
import YSegmented from '../ui/YSegmented.vue'
import YNumber from '../ui/YNumber.vue'

const model = defineModel<components['schemas']['AgentProfileModel']>({ required: true })
const efforts = (
  [
    ['default', 'effortDefault'],
    ['off', 'effortOff'],
    ['low', 'effortLow'],
    ['medium', 'effortMedium'],
    ['high', 'effortHigh'],
  ] as const
).map(([value, label]) => ({ value, label: t(label) }))
const numbers = [
  { key: 'context_window', label: 'agentContextWindow', min: 8192, max: 2000000, step: 1000 },
  {
    key: 'compaction_threshold',
    label: 'agentCompactionThreshold',
    min: 0.2,
    max: 0.85,
    step: 0.05,
    precision: 2,
  },
  { key: 'request_timeout', label: 'modelRequestTimeout', min: 1, max: 300, unit: 's' },
  { key: 'max_requests', label: 'agentRequestBudget', min: 1, max: 1000 },
  { key: 'max_tool_calls', label: 'agentToolBudget', min: 1, max: 4096 },
  { key: 'max_tokens', label: 'agentTokenBudget', min: 1000, max: 100000000, step: 100000 },
  { key: 'max_runtime_seconds', label: 'agentTimeBudget', min: 5, max: 86400, step: 60, unit: 's' },
] as const satisfies readonly {
  key: keyof typeof model.value
  label: TextKey
  min: number
  max: number
  step?: number
  precision?: number
  unit?: string
}[]
const advanced = numbers.map((field) => ({
  step: 1 as number,
  precision: undefined as number | undefined,
  unit: undefined as string | undefined,
  ...field,
}))
</script>

<template>
  <div class="model-options">
    <div class="settings-row">
      <span>{{ t('supportsVision') }}</span>
      <YSwitch v-model="model.supports_vision" :aria-label="t('supportsVision')" />
    </div>
    <div class="settings-row">
      <span>{{ t('reasoningEffortSupported') }}</span>
      <YSwitch
        v-model="model.reasoning_effort_supported"
        :aria-label="t('reasoningEffortSupported')"
      />
    </div>
    <div v-if="model.reasoning_effort_supported" class="settings-row">
      <span>{{ t('reasoningEffort') }}</span>
      <YSegmented
        v-model="model.reasoning_effort"
        :options="efforts"
        :aria-label="t('reasoningEffort')"
      />
    </div>
    <div class="settings-row">
      <span>{{ t('showReasoning') }}</span>
      <YSwitch v-model="model.show_reasoning" :aria-label="t('showReasoning')" />
    </div>
    <details class="model-advanced">
      <summary>{{ t('agentContextAndBudget') }}</summary>
      <div v-for="field in advanced" :key="field.key" class="settings-row">
        <span>{{ t(field.label) }}</span>
        <YNumber
          v-model="model[field.key]"
          :min="field.min"
          :max="field.max"
          :step="field.step"
          :precision="field.precision"
          :unit="field.unit"
          :aria-label="t(field.label)"
        />
      </div>
    </details>
  </div>
</template>

<style scoped>
.model-options {
  border-top: 1px solid var(--yz-border);
}
.model-options .settings-row {
  grid-template-columns: minmax(0, 1fr) auto;
  min-height: 40px;
}
.model-advanced {
  border-top: 1px solid var(--yz-border);
}
.model-advanced summary {
  padding: 10px 14px;
  color: var(--yz-muted);
  cursor: pointer;
}
</style>
