import type { WorkbenchMode } from '../workbench/mode'
import type { DocumentType } from '../stores/workbench'
import type { PanelTab } from '../agentic/workspace'

export interface MapStatusContext {
  workspaceOpen: boolean
  workspaceVisible: boolean
  mode: WorkbenchMode
  mapDocumentVisible: boolean
  libraryOpen: boolean
  modelopsOpen: boolean
  panelOpen: boolean
  panelTab: PanelTab
  panelDocument: DocumentType
}

/** The global coordinates belong to the shared workbench map, not embedded previews. */
export function mapStatusVisible(context: MapStatusContext): boolean {
  if (!context.workspaceOpen || !context.workspaceVisible || !context.mapDocumentVisible)
    return false
  if (context.mode === 'classic') return true
  return (
    !context.libraryOpen &&
    !context.modelopsOpen &&
    context.panelOpen &&
    context.panelTab === 'map' &&
    context.panelDocument === 'map'
  )
}
