import { t, type TextKey } from '../app/i18n'

const names: Record<string, TextKey> = {
  search_web: 'webSearch',
  read_web_page: 'webReadPage',
  create_office_document: 'agentToolOfficeCreate',
  publish_office_document: 'agentToolOfficePublish',
  list_skill_library: 'agentToolSkillCatalog',
  register_project_skill: 'agentToolSkillRegister',
  list_import_directory: 'agentToolImportDirectory',
  inspect_import_source: 'agentToolImportSource',
  audit_import_observation: 'agentToolImportAudit',
  read_legacy_model_algorithms: 'agentToolLegacyCatalog',
  submit_legacy_model_analysis: 'agentToolLegacyRun',
  submit_pointcloud_traits: 'agentToolPointcloudRun',
  read_pointcloud_input: 'agentToolPointcloudInput',
  read_scientific_results: 'agentToolScientificResults',
  submit_raster_regression: 'agentToolRasterRegression',
  read_phenotype_algorithms: 'agentToolAlgorithms',
  set_raster_elevation_metadata: 'agentToolElevation',
  preflight_phenotype_batch: 'agentToolBatchPreview',
  submit_phenotype_batch: 'agentToolBatchSubmit',
  read_phenotype_batch: 'agentToolBatchRead',
  read_measurements: 'agentToolMeasurements',
  submit_phenotype_measurement: 'agentToolMeasure',
  read_phenotype_recipes: 'agentToolRecipes',
  save_phenotype_recipe: 'agentToolSaveRecipe',
  replay_phenotype_recipe: 'agentToolReplayRecipe',
  submit_phenotype_analysis: 'agentToolAnalysis',
  read_phenotype_analysis: 'agentToolReadAnalysis',
  submit_phenotype_report: 'agentToolReport',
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
  read_import_context: 'agentToolImportContext',
  ensure_import_experiment: 'agentToolEnsureExperiment',
  ensure_daily_observation: 'agentToolEnsureObservation',
  submit_data_import: 'agentToolImportData',
  submit_plot_mask_import: 'agentToolImportMask',
  save_imported_plot_mask: 'agentToolSaveMask',
  arrange_observation_rasters: 'agentToolArrangeRasters',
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
  show_result_table: 'agentToolResultTable',
  show_result_sections: 'agentToolResultSections',
  show_classic_page: 'agentToolClassicPage',
  show_classic_pages: 'agentToolClassicPages',
  list_classic_pages: 'agentToolClassicCatalog',
  list_attachments: 'agentToolListAttachments',
  inspect_attachment: 'agentToolInspectAttachment',
  read_attachment_text: 'agentToolReadAttachment',
  read_vector_attributes: 'agentToolVectorAttributes',
  view_attachment_image: 'agentToolViewImage',
  search_memory: 'agentToolSearchMemory',
  save_memory: 'agentToolSaveMemory',
  update_memory: 'agentToolUpdateMemory',
  invalidate_memory: 'agentToolInvalidateMemory',
  get_current_datetime: 'agentToolGetDatetime',
  list_recent_projects: 'agentToolListProjects',
  get_project: 'agentToolGetProject',
  create_project: 'agentToolCreateProject',
  update_project: 'agentToolUpdateProject',
  delete_project: 'agentToolDeleteProject',
  open_project: 'agentToolOpenProject',
}

const icons: Record<string, string> = {
  search_web: 'globe',
  read_web_page: 'globe',
  read_phenotype_algorithms: 'apps',
  read_measurements: 'table',
  submit_phenotype_measurement: 'beaker',
  read_phenotype_recipes: 'document',
  save_phenotype_recipe: 'save',
  replay_phenotype_recipe: 'flash',
  submit_phenotype_analysis: 'data_area',
  read_phenotype_analysis: 'data_area',
  submit_phenotype_report: 'document_arrow_down',
  read_script_tool_contract: 'document',
  list_script_tools: 'apps',
  register_script_tool: 'wand',
  run_script_tool: 'flash',
  read_observation: 'search',
  read_plot_context: 'search',
  propose_plot_changes: 'draw_shape',
  read_workspace_context: 'database',
  discover_capabilities: 'apps',
  write_plan: 'task_list_square_ltr',
  read_plan: 'task_list_square_ltr',
  submit_preprocess: 'flash',
  read_import_context: 'database',
  ensure_import_experiment: 'folder_add',
  ensure_daily_observation: 'calendar_ltr',
  submit_data_import: 'image',
  submit_plot_mask_import: 'shapes',
  save_imported_plot_mask: 'draw_shape',
  arrange_observation_rasters: 'image',
  read_job: 'history',
  wait_for_job: 'history',
  execute_native: 'flash',
  submit_native_job: 'flash',
  list_files: 'folder',
  read_file: 'document',
  write_file: 'edit',
  load_capability: 'apps',
  delegate_task: 'branch_fork',
  render_ui: 'shapes',
  show_result_table: 'table',
  show_result_sections: 'document',
  show_classic_page: 'board',
  show_classic_pages: 'board',
  list_classic_pages: 'board',
  list_attachments: 'attach',
  inspect_attachment: 'attach',
  read_attachment_text: 'attach',
  read_vector_attributes: 'table',
  view_attachment_image: 'image',
  search_memory: 'search',
  save_memory: 'brain_circuit',
  update_memory: 'brain_circuit',
  invalidate_memory: 'brain_circuit',
  get_current_datetime: 'calendar_ltr',
  list_recent_projects: 'folder_open',
  get_project: 'folder_open',
  create_project: 'folder_add',
  update_project: 'edit',
  delete_project: 'delete',
  open_project: 'folder_open',
}

/** Icon for a tool row; the identifier decides, with a verb-prefix fallback for MCP and scripts. */
export function toolIcon(name: string) {
  if (icons[name]) return icons[name]
  if (/(^|_)(search|find|query)(_|$)/.test(name)) return 'search'
  if (/(^|_)(write|save|update|edit|create|add)(_|$)/.test(name)) return 'edit'
  if (/(^|_)(delete|remove)(_|$)/.test(name)) return 'delete'
  if (/(^|_)(run|execute|submit)(_|$)/.test(name)) return 'flash'
  if (/(^|_)(read|get|list|view)(_|$)/.test(name)) return 'document'
  return 'cube'
}

/** Localized tool label; unknown tools (MCP, scripts) keep their own identifier. */
export function toolLabel(name: string) {
  return names[name] ? t(names[name]) : name
}

/** One short argument hint for a tool row, never the whole payload. */
export function argumentHint(args: string) {
  try {
    const value = JSON.parse(args || '{}') as Record<string, unknown>
    for (const key of [
      'path',
      'query',
      'name',
      'observation_id',
      'attachment_id',
      'capability_id',
      'content',
    ])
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
