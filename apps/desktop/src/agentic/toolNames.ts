import { t, type TextKey } from '../app/i18n'

const names: Record<string, TextKey> = {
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
  render_ui: 'agentToolRenderUi',
  list_attachments: 'agentToolListAttachments',
  inspect_attachment: 'agentToolInspectAttachment',
  read_attachment_text: 'agentToolReadAttachment',
  read_vector_attributes: 'agentToolVectorAttributes',
  view_attachment_image: 'agentToolViewImage',
  search_memory: 'agentToolSearchMemory',
  save_memory: 'agentToolSaveMemory',
  update_memory: 'agentToolUpdateMemory',
  invalidate_memory: 'agentToolInvalidateMemory',
}

/** Localized tool label; unknown tools (MCP, scripts) keep their own identifier. */
export function toolLabel(name: string) {
  return names[name] ? t(names[name]) : name
}

/** One short argument hint for a tool row, never the whole payload. */
export function argumentHint(args: string) {
  try {
    const value = JSON.parse(args || '{}') as Record<string, unknown>
    for (const key of ['path', 'query', 'name', 'observation_id', 'attachment_id', 'capability_id', 'content'])
      if (typeof value[key] === 'string' && value[key]) return String(value[key]).slice(0, 60)
  } catch {
    return ''
  }
  return ''
}

export function formatJson(text: string | undefined) {
  if (!text) return ''
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}
