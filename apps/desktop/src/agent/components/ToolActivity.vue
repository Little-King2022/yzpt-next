<script setup lang="ts">
import { isToolUIPart, getToolName, type UIMessage } from 'ai'
import { t, type TextKey } from '../../app/i18n'
import { computed } from 'vue'
import Icon from '../../app/Icon.vue'
const props = defineProps<{ part: UIMessage['parts'][number] }>()
const pending = computed(
  () =>
    isToolUIPart(props.part) && ['input-streaming', 'input-available'].includes(props.part.state),
)
const result = computed(() => ('output' in props.part ? props.part.output : undefined))
const facts = computed(() => {
  if (!result.value || typeof result.value !== 'object' || Array.isArray(result.value)) return []
  return Object.entries(result.value)
    .filter(
      ([key, value]) =>
        [
          'name',
          'status',
          'dataset_count',
          'exit_code',
          'duration_seconds',
          'path_rel',
          'message',
        ].includes(key) &&
        (typeof value === 'string' || typeof value === 'number'),
    )
    .slice(0, 6)
})
const fieldNames: Record<string, TextKey> = {
  name: 'taskName',
  status: 'state',
  dataset_count: 'agentDatasetCount',
  exit_code: 'agentExitCode',
  duration_seconds: 'agentDuration',
  path_rel: 'source',
  message: 'details',
}
const states: Record<string, TextKey> = {
  'input-streaming': 'toolPending',
  'input-available': 'toolInput',
  'output-available': 'toolComplete',
  'output-error': 'toolError',
}
const toolNames: Record<string, TextKey> = {
  read_script_tool_contract: 'agentToolScriptContract',
  list_script_tools: 'agentToolScriptCatalog',
  register_script_tool: 'agentToolScriptRegister',
  run_script_tool: 'agentToolScriptRun',
  read_observation: 'agentToolReadObservation',
  read_plot_context: 'agentToolReadPlots',
  propose_plot_changes: 'agentToolProposePlots',
  read_workspace_context: 'agentToolReadWorkspace',
  discover_capabilities: 'agentToolDiscover',
  write_plan: 'agentToolWritePlan',
  read_plan: 'agentToolReadPlan',
  submit_preprocess: 'agentToolPreprocess',
  read_job: 'agentToolReadJob',
  wait_for_job: 'agentToolWaitJob',
  execute_native: 'agentToolExecute',
  submit_native_job: 'agentToolNativeJob',
  list_files: 'agentToolListFiles',
  read_file: 'agentToolReadFile',
  write_file: 'agentToolWriteFile',
  load_capability: 'agentToolLoad',
  delegate_task: 'agentToolDelegate',
}
</script>
<template>
  <details
    v-if="isToolUIPart(part)"
    class="tool-activity"
    :class="{ pending, failed: part.state === 'output-error' }"
    :data-tool="getToolName(part)"
  >
    <summary>
      <span class="tool-symbol"
        ><span v-if="pending" class="spinner small" /><Icon
          v-else
          :name="part.state === 'output-error' ? 'error_circle' : 'checkmark'"
          :size="15"
      /></span>
      <span class="tool-title">{{
        toolNames[getToolName(part)] ? t(toolNames[getToolName(part)]) : getToolName(part)
      }}</span
      ><span class="tool-state">{{ t(states[part.state] || 'toolPending') }}</span
      ><Icon class="disclosure" name="chevron_right" :size="14" />
    </summary>
    <div class="tool-body">
      <div class="tool-identifier mono muted">{{ getToolName(part) }}</div>
      <dl v-if="facts.length" class="tool-facts">
        <template v-for="[key, value] in facts" :key="key"
          ><dt>{{ t(fieldNames[key]) }}</dt>
          <dd>{{ value }}</dd></template
        >
      </dl>
      <details v-if="part.input !== undefined" class="tool-payload">
        <summary>{{ t('agentToolArguments') }}</summary>
        <pre>{{ JSON.stringify(part.input, null, 2) }}</pre>
      </details>
      <details v-if="result !== undefined" class="tool-payload">
        <summary>{{ t('agentToolResult') }}</summary>
        <pre>{{ typeof result === 'string' ? result : JSON.stringify(result, null, 2) }}</pre>
      </details>
      <p v-if="'errorText' in part && part.errorText" role="alert">{{ part.errorText }}</p>
    </div>
  </details>
</template>
<style scoped>
.tool-activity {
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  margin: 8px 0;
  background: color-mix(in srgb, var(--yz-subtle) 65%, transparent);
  overflow: hidden;
  transition: border-color 180ms;
}
.tool-activity > summary {
  display: flex;
  align-items: center;
  padding: 11px 13px;
  gap: 8px;
  cursor: pointer;
}
.tool-title {
  flex: 1;
  font-size: 12px;
}
.tool-symbol {
  display: flex;
  color: var(--yz-accent);
}
.tool-state {
  font-size: 10px;
  color: var(--yz-muted);
}
.disclosure {
  color: var(--yz-faint);
  transition: transform 180ms;
}
.tool-activity[open] > summary .disclosure {
  transform: rotate(90deg);
}
.tool-activity[open] {
  border-color: var(--yz-border-strong);
}
.tool-activity.failed .tool-symbol {
  color: var(--yz-danger);
}
.tool-activity.pending {
  border-color: color-mix(in srgb, var(--yz-accent) 30%, var(--yz-border));
}
.tool-body {
  border-top: 1px solid var(--yz-border);
  padding: 12px 14px;
  animation: agent-enter 160ms;
}
.tool-identifier {
  font-size: 10px;
  margin-bottom: 10px;
}
.tool-facts {
  display: grid;
  grid-template-columns: max-content 1fr;
  font-size: 12px;
  gap: 6px 16px;
  margin: 0 0 12px;
}
.tool-facts dt {
  color: var(--yz-muted);
}
.tool-facts dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.tool-payload {
  margin-top: 8px;
  font-size: 11px;
  color: var(--yz-muted);
}
.tool-payload summary {
  cursor: pointer;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
  max-height: 240px;
  overflow: auto;
  font-size: 11px;
  background: var(--yz-panel);
  padding: 12px;
  border-radius: 7px;
  color: var(--yz-text);
  font-family: var(--yz-mono);
  line-height: 1.6;
}
</style>
