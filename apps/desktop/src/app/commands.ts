import { shortcutKey } from './shortcuts'
import { computed } from 'vue'
import { tools } from './tools'
import { useWorkbench } from '../stores/workbench'
import type { TextKey } from './i18n'
import { bandPresets } from '../map/raster'
import { removePlots } from './plotActions'
import { revealDataset } from './datasetActions'
import { useSettingsDialog } from '../stores/settings'
import { useWorkbenchMode } from '../stores/mode'
import { useAgentic } from '../agentic/workspace'
import { usePhenotypeView } from '../phenotyping/state'
import { useModelops, type WorkshopView } from '../stores/modelops'

export type Context = Record<string, string | number | boolean | undefined>
export interface Command {
  menu?: string[]
  id: string
  title: TextKey
  icon: string
  featureId: string
  shortcut?: string
  flag?: 'wip' | 'stub' | 'hidden'
  when?: string
  checked?: () => boolean
  run(): void | Promise<unknown>
}

// Small, closed grammar; no JavaScript evaluation or property traversal.
export function when(expression: string | undefined, context: Context): boolean {
  if (!expression) return true
  const tokens =
    expression
      .match(/\s*(?:&&|\|\||==|!=|[!()]|"[^"\\]*"|'[^'\\]*'|[\w.]+)\s*/g)
      ?.map((value) => value.trim()) || []
  if (tokens.join('') !== expression.replace(/\s/g, '')) return false
  let index = 0
  const atom = (): string | number | boolean | undefined => {
    const token = tokens[index++]
    if (token === '!') return !atom()
    if (token === '(') {
      const result = or()
      if (tokens[index++] !== ')') throw new Error('parenthesis')
      return result
    }
    if (!token) throw new Error('operand')
    if (/^['"]/.test(token)) return token.slice(1, -1)
    if (token === 'true' || token === 'false') return token === 'true'
    if (/^\d+$/.test(token)) return Number(token)
    if (!/^[\w.]+$/.test(token)) throw new Error('token')
    return context[token]
  }
  const compare = (): unknown => {
    const left = atom()
    const operator = tokens[index]
    if (operator === '==' || operator === '!=') {
      index++
      const right = atom()
      return operator === '==' ? left === right : left !== right
    }
    return left
  }
  const and = (): boolean => {
    let result = Boolean(compare())
    while (tokens[index] === '&&') {
      index++
      const right = Boolean(compare())
      result = result && right
    }
    return result
  }
  const or = (): boolean => {
    let result = and()
    while (tokens[index] === '||') {
      index++
      const right = and()
      result = result || right
    }
    return result
  }
  try {
    const result = or()
    return index === tokens.length && result
  } catch {
    return false
  }
}

type Store = ReturnType<typeof useWorkbench>
const registries = new WeakMap<Store, ReturnType<typeof createRegistry>>()

export function useCommands() {
  const store = useWorkbench()
  let registry = registries.get(store)
  if (!registry) {
    registry = createRegistry(store)
    registries.set(store, registry)
  }
  return registry
}

function createRegistry(store: Store) {
  const definitions: Command[] = []
  function add(command: Omit<Command, 'featureId'> & { featureId?: string }) {
    definitions.push({ featureId: 'F-APP-03', ...command })
  }
  const dialog = (name: string) => () => {
    store.dialog = name
  }
  const tool = (name: string) => () => {
    store.stopTools()
    store.tool = name
    store.mapAction(name)
    store.openDocument('map')
  }
  /** Checked map tools toggle: activating the current one again returns to selection. */
  const toggleTool = (name: string) => () => tool(store.tool === name ? 'select' : name)()
  // Project and trial structure
  add({
    id: 'project.new',
    title: 'newProject',
    icon: 'folder_add',
    featureId: 'F-PRJ-01',
    shortcut: 'Ctrl+N',
    run: dialog('project'),
  })
  add({
    id: 'project.open',
    title: 'openProject',
    icon: 'folder_open',
    featureId: 'F-PRJ-01',
    shortcut: 'Ctrl+O',
    run: store.openWorkspace,
  })
  add({
    id: 'project.close',
    title: 'closeProject',
    icon: 'dismiss',
    featureId: 'F-PRJ-01',
    when: 'workspace.open',
    run: store.closeWorkspace,
  })
  add({
    id: 'project.properties',
    title: 'projectProperties',
    icon: 'folder',
    featureId: 'F-PRJ-04',
    when: 'workspace.open',
    run: dialog('projectProperties'),
  })
  add({
    id: 'experiment.new',
    title: 'newExperiment',
    icon: 'beaker',
    featureId: 'F-PRJ-02',
    when: 'workspace.open',
    run: dialog('experiment'),
  })
  add({
    id: 'experiment.delete',
    title: 'deleteExperiment',
    icon: 'delete',
    featureId: 'F-PRJ-02',
    when: 'experiment.open && !job.running',
    run: () => store.confirmDelete('experiment', store.activeExperiment!),
  })
  add({
    id: 'observation.new',
    title: 'newObservation',
    icon: 'camera_add',
    featureId: 'F-PRJ-03',
    when: 'experiment.open',
    shortcut: 'Ctrl+Shift+N',
    run: dialog('observation'),
  })
  add({
    id: 'observation.delete',
    title: 'deleteObservation',
    icon: 'delete',
    featureId: 'F-PRJ-03',
    when: 'observation.open && !job.running',
    run: () => store.confirmDelete('observation', store.activeObservation!),
  })
  for (const [kind, title, icon] of [
    ['raster', 'importRaster', 'image_add'],
    ['table', 'importTable', 'document_table'],
    ['pointcloud', 'importCloud', 'cube'],
  ] as const)
    add({
      id: `data.${kind}`,
      title,
      icon,
      featureId: 'F-PRJ-05',
      when: 'observation.open',
      run: () => store.importData(kind),
    })
  // Documents and panels
  add({
    id: 'view.overview',
    title: 'overview',
    icon: 'board',
    featureId: 'F-PRJ-06',
    when: 'workspace.open',
    run: () => store.openDocument('overview'),
  })
  add({
    id: 'view.map',
    title: 'map',
    icon: 'map',
    featureId: 'F-GEO-01',
    when: 'workspace.open',
    run: () => store.openDocument('map'),
  })
  add({
    id: 'view.attributes',
    title: 'attributes',
    icon: 'table',
    featureId: 'F-PLT-05',
    when: 'observation.open',
    run: () => store.openDocument('attributes'),
  })
  add({
    id: 'view.tasks',
    title: 'tasks',
    icon: 'task_list_square_ltr',
    featureId: 'F-APP-05',
    when: 'workspace.open',
    run: () => store.openDocument('tasks'),
  })
  add({
    id: 'view.catalog',
    title: 'catalog',
    icon: 'database',
    featureId: 'F-DAT-01',
    when: 'workspace.open',
    run: () => store.openDocument('catalog'),
  })
  add({
    id: 'view.explorer',
    title: 'explorer',
    icon: 'panel_left',
    featureId: 'F-APP-01',
    checked: () => store.panels.explorer,
    run: () => store.togglePanel('explorer'),
  })
  add({
    id: 'view.inspector',
    title: 'inspector',
    icon: 'panel_right',
    featureId: 'F-APP-01',
    checked: () => store.panels.inspector,
    run: () => store.togglePanel('inspector'),
  })
  add({
    id: 'system.theme',
    title: 'theme',
    icon: 'weather_moon',
    featureId: 'F-APP-02',
    checked: () => store.theme === 'dark',
    run: store.toggleTheme,
  })
  add({
    id: 'system.layout',
    title: 'resetLayout',
    icon: 'arrow_reset',
    featureId: 'F-APP-01',
    run: () => store.resetLayout(),
  })
  add({
    id: 'system.about',
    title: 'about',
    icon: 'info',
    featureId: 'F-SYS-02',
    run: () => useSettingsDialog().show('about'),
  })
  // Map navigation and query
  for (const [id, title, icon, featureId, toggle] of [
    ['pan', 'pan', 'hand_left', 'F-GEO-01', true],
    ['rotate', 'rotateMap', 'arrow_clockwise', 'F-GEO-01', true],
    ['north', 'northUp', 'arrow_reset', 'F-GEO-01', false],
    ['zoomIn', 'zoomIn', 'zoom_in', 'F-GEO-01', false],
    ['zoomOut', 'zoomOut', 'zoom_out', 'F-GEO-01', false],
    ['extent', 'extent', 'zoom_fit', 'F-GEO-01', false],
    ['previous', 'previous', 'arrow_left', 'F-GEO-01', false],
    ['next', 'next', 'arrow_right', 'F-GEO-01', false],
    ['actualSize', 'actualSize', 'frame', 'F-GEO-01', false],
    ['identify', 'identify', 'info', 'F-GEO-03', true],
    ['distance', 'distance', 'ruler', 'F-GEO-04', true],
    ['area', 'area', 'shape_union', 'F-GEO-04', true],
  ] as const)
    add({
      id: `map.${id}`,
      title,
      icon,
      featureId,
      when: 'observation.open',
      checked: toggle ? () => store.tool === id : undefined,
      run: toggle ? toggleTool(id) : () => store.mapAction(id),
    })
  add({
    id: 'map.swipe',
    title: 'swipeCompare',
    icon: 'arrow_swap',
    featureId: 'F-GEO-09',
    when: 'observation.open && data.comparable',
    run: () => {
      store.openDocument('map')
      store.mapAction('swipe')
    },
  })
  add({
    id: 'map.goto',
    title: 'goto',
    icon: 'location',
    featureId: 'F-GEO-01',
    when: 'observation.open',
    run: dialog('goto'),
  })
  add({
    id: 'map.clear',
    title: 'clearSelection',
    icon: 'dismiss_circle',
    featureId: 'F-GEO-03',
    when: 'selection.any',
    run: () => {
      store.selectedIds = []
    },
  })
  // Raster layer (contextual)
  add({
    id: 'layer.trueColor',
    title: 'trueColor',
    icon: 'image',
    featureId: 'F-GEO-05',
    when: 'layer.raster',
    run: () => store.mapAction('preset', 'true'),
  })
  add({
    id: 'layer.falseColor',
    title: 'falseColor',
    icon: 'leaf_two',
    featureId: 'F-GEO-05',
    when: 'layer.multiband',
    run: () => store.mapAction('preset', 'false'),
  })
  add({
    id: 'layer.zoom',
    title: 'zoomToLayer',
    icon: 'zoom_fit',
    featureId: 'F-GEO-02',
    when: 'layer.raster',
    run: () => store.mapAction('extent'),
  })
  add({
    id: 'layer.properties',
    title: 'layerProperties',
    icon: 'paint_brush',
    featureId: 'F-GEO-05',
    when: 'layer.selected',
    run: () => {
      store.selectedIds = []
      store.inspectorFocus = 'layer'
      if (!store.panels.inspector) store.togglePanel('inspector')
    },
  })
  add({
    id: 'data.reveal',
    title: 'openFolder',
    icon: 'folder_open',
    when: 'layer.selected',
    run: () => revealDataset(store.datasetId),
  })
  // Digital plots
  add({
    id: 'plot.grid',
    title: 'gridPlots',
    icon: 'grid_dots',
    featureId: 'F-PLT-01',
    when: 'observation.open',
    checked: () => store.grid.active,
    run: () => {
      if (store.grid.active) return store.stopTools()
      store.stopTools()
      store.selectedIds = []
      store.grid.active = true
      store.tool = 'grid'
      store.mapAction('grid')
      store.openDocument('map')
      if (!store.panels.inspector) store.togglePanel('inspector')
    },
  })
  add({
    id: 'plot.autoLabel',
    title: 'autoLabel',
    icon: 'sparkle',
    featureId: 'F-PLT-03',
    when: 'layer.raster',
    run: dialog('autoLabel'),
  })
  add({
    id: 'plot.apply',
    title: 'applyPlots',
    icon: 'copy',
    featureId: 'F-PLT-02',
    when: 'observation.open && plots.empty',
    run: dialog('apply'),
  })
  add({
    id: 'plot.import',
    title: 'importPlots',
    icon: 'document_arrow_up',
    featureId: 'F-PLT-08',
    when: 'observation.open',
    run: store.importPlots,
  })
  for (const [id, title, icon] of [
    ['draw', 'polygon', 'draw_shape'],
    ['rectangle', 'rectangle', 'rectangle_landscape'],
    ['rotatedRectangle', 'rotatedRectangle', 'shapes'],
    ['select', 'select', 'cursor'],
    ['modify', 'modify', 'edit'],
    ['translate', 'translate', 'arrow_move'],
  ] as const)
    add({
      id: `plot.${id}`,
      title,
      icon,
      featureId: 'F-PLT-04',
      when: 'observation.open',
      checked: () => store.tool === id,
      run: tool(id),
    })
  add({
    id: 'plot.snap',
    title: 'snap',
    icon: 'select_object',
    featureId: 'F-PLT-04',
    when: 'observation.open',
    checked: () => store.snapping,
    run: () => {
      store.snapping = !store.snapping
    },
  })
  add({
    id: 'plot.remove',
    title: 'remove',
    icon: 'delete',
    featureId: 'F-PLT-04',
    when: 'selection.any',
    shortcut: 'Delete',
    run: () => removePlots(store.selectedIds),
  })
  add({
    id: 'plot.undo',
    title: 'undo',
    icon: 'arrow_undo',
    featureId: 'F-PLT-04',
    when: 'editing.undo',
    shortcut: 'Ctrl+Z',
    run: store.undo,
  })
  add({
    id: 'plot.redo',
    title: 'redo',
    icon: 'arrow_redo',
    featureId: 'F-PLT-04',
    when: 'editing.redo',
    shortcut: 'Ctrl+Y',
    run: store.redo,
  })
  add({
    id: 'plot.save',
    title: 'savePlots',
    icon: 'save',
    featureId: 'F-PLT-07',
    when: 'observation.open && plots.dirty',
    shortcut: 'Ctrl+S',
    run: () => store.savePlots(),
  })
  add({
    id: 'plot.fields',
    title: 'plotFields',
    icon: 'tag',
    featureId: 'F-PLT-05',
    when: 'workspace.open',
    run: dialog('plotFields'),
  })
  add({
    id: 'plot.batchEdit',
    title: 'batchEdit',
    icon: 'table_edit',
    featureId: 'F-PLT-05',
    when: 'selection.any',
    run: dialog('batchEdit'),
  })
  add({
    id: 'plot.export',
    title: 'exportPlots',
    icon: 'document_arrow_down',
    featureId: 'F-PLT-08',
    when: 'observation.open && !plots.empty',
    run: dialog('export'),
  })

  const preprocessIcons: Record<string, string> = {
    plot_split: 'grid',
    mosaic: 'image_multiple',
    convert: 'arrow_swap',
    standardize: 'ruler',
    clip: 'cut',
    reproject: 'globe',
    resample: 'arrow_maximize',
    stack: 'layer',
  }
  for (const [id, definition] of Object.entries(tools))
    add({
      id: `preprocess.${id}`,
      title: definition.title,
      icon: preprocessIcons[id] ?? 'image',
      featureId: definition.featureId,
      when:
        id === 'plot_split'
          ? 'workspace.open && observation.open && plots.saved && data.raster'
          : 'workspace.open && observation.open',
      run: dialog(`preprocess:${id}`),
    })
  for (const [id, featureId, flag, icon] of [
    ['radiometric', 'F-PRE-05', 'stub', 'color'],
    ['geometric', 'F-PRE-06', 'stub', 'frame'],
    ['registration', 'F-PRE-07', 'stub', 'target'],
    ['atmospheric', 'F-GIS-14', 'wip', 'weather_sunny'],
  ] as const)
    add({
      id: `correction.${id}`,
      title: id,
      icon,
      featureId,
      flag,
      when: 'workspace.open && observation.open',
      run: dialog(`correction:${id}`),
    })
  for (const [id, title, tab, icon, featureId] of [
    ['design', 'phenotypeDesign', 'trialDesign', 'grid_dots', undefined],
    ['measure', 'phenotypeMeasure', 'measure', 'beaker', 'F-ANA-15'],
    ['height', 'phenotypeHeight', 'height', 'data_area', undefined],
    ['qc', 'phenotypeQuality', 'workflowQc', 'task_list_square_ltr', undefined],
    ['selection', 'phenotypeSelection', 'selection', 'leaf_two', undefined],
    ['models', 'phenotypeModels', 'models', 'cube', 'F-ANA-02'],
    ['pointcloud', 'phenotypePointcloud', 'pointcloud', 'grid_dots', 'F-ANA-03'],
    ['results', 'phenotypeResults', 'results', 'table', 'F-ANA-16'],
    ['analysis', 'phenotypeAnalysis', 'analysis', 'data_area', 'F-SEL-01'],
    ['rasterRegression', 'phenotypeRasterRegression', 'rasterRegression', 'data_area', 'F-SEL-02'],
  ] as const)
    add({
      id: `phenotype.${id}`,
      title,
      icon,
      ...(featureId && { featureId }),
      when: 'workspace.open',
      run: () => {
        usePhenotypeView().show(tab)
        if (useWorkbenchMode().mode === 'agentic') useAgentic().showDocument('phenotyping')
        else store.openDocument('phenotyping')
      },
    })
  for (const [view, title, icon] of [
    ['datasets', 'modelopsDatasets', 'image_multiple'],
    ['training', 'modelopsTraining', 'data_usage'],
    ['evaluation', 'modelopsEvaluation', 'checkmark_circle'],
    ['models', 'modelopsLibrary', 'cube'],
  ] as const)
    add({
      id: `modelops.${view}`,
      title,
      icon,
      featureId: 'F-CVM-01',
      run: () => {
        useModelops().view = view as WorkshopView
        if (useWorkbenchMode().mode === 'agentic') useWorkbenchMode().modelopsOpen = true
        else store.openDocument('modelops')
      },
    })
  const context = computed<Context>(() => ({
    'workspace.open': !!store.workspace.path,
    'experiment.open': !!store.experimentId,
    'observation.open': !!store.observationId,
    'layer.selected': !!store.datasetId,
    'layer.raster': store.activeDataset?.data.kind === 'raster',
    'layer.multiband':
      store.activeDataset?.data.kind === 'raster' && !!bandPresets(store.activeDataset).falseColor,
    'selection.any': store.selectedIds.length > 0,
    'plots.saved': (store.stats[store.observationId]?.plots || 0) > 0,
    'data.raster': store.datasets.some((item) => item.data.kind === 'raster'),
    'data.comparable': store.datasets.filter((item) => item.data.kind === 'raster').length >= 2,
    'plots.empty': store.collection.features.length === 0,
    'plots.dirty': store.dirty,
    'editing.undo': store.canUndo,
    'editing.redo': store.canRedo,
    'job.running': store.running.length > 0,
  }))
  const byId = Object.fromEntries(definitions.map((command) => [command.id, command]))
  byId['data.raster'].menu = ['data.raster', 'data.table', 'data.pointcloud']
  function enabled(command: Command) {
    return (
      store.connected &&
      !store.workspaceLoad &&
      !store.workspaceLoadError &&
      command.flag !== 'hidden' &&
      when(command.when, context.value)
    )
  }
  async function execute(id: string) {
    const command = byId[id]
    if (command && enabled(command) && command.flag !== 'wip')
      await store.perform(async () => command.run())
  }
  function keydown(event: KeyboardEvent) {
    const key = shortcutKey(event)
    if (!key) return
    const target = event.target instanceof Element ? event.target : null
    if (
      target?.closest(
        'input,textarea,select,[contenteditable],.context-menu,[role=dialog],[role=alertdialog]',
      )
    )
      return
    // Focused lists own their row keys, including the macOS Delete alias.
    if (target?.closest('[data-own-keys]') && !key.startsWith('Ctrl+')) return
    if (document.querySelector('.el-overlay:not([style*="display: none"])')) return
    if (document.querySelector('.y-overlay')) return
    const command = definitions.find((item) => item.shortcut === key)
    if (command && enabled(command)) {
      event.preventDefault()
      void execute(command.id)
    }
  }
  return { definitions, byId, enabled, execute, keydown }
}
