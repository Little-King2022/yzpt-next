// SPDX-License-Identifier: AGPL-3.0-only
import { computed } from 'vue'
import { useWorkbench } from '../stores/workbench'
import type { TextKey } from './i18n'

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

export function useCommands() {
  const store = useWorkbench()
  const definitions: Command[] = []
  function add(
    id: string,
    title: TextKey,
    icon: string,
    featureId: string,
    run: Command['run'],
    enabled?: string,
    shortcut?: string,
    flag?: Command['flag'],
  ) {
    definitions.push({ id, title, icon, featureId, run, when: enabled, shortcut, flag })
  }
  add(
    'project.new',
    'newProject',
    'folder_add',
    'F-PRJ-01',
    () => {
      store.dialog = 'project'
    },
    undefined,
    'Ctrl+N',
  )
  add(
    'project.open',
    'openProject',
    'folder_open',
    'F-PRJ-01',
    store.openWorkspace,
    undefined,
    'Ctrl+O',
  )
  add(
    'project.close',
    'closeProject',
    'dismiss',
    'F-PRJ-01',
    store.closeWorkspace,
    'workspace.open',
  )
  add(
    'project.properties',
    'projectProperties',
    'settings',
    'F-PRJ-04',
    () => {
      store.dialog = 'projectProperties'
    },
    'workspace.open',
  )
  add(
    'experiment.new',
    'newExperiment',
    'beaker',
    'F-PRJ-02',
    () => {
      store.dialog = 'experiment'
    },
    'workspace.open',
  )
  add(
    'experiment.edit',
    'editExperiment',
    'settings',
    'F-PRJ-02',
    () => {
      store.dialog = 'editExperiment'
    },
    'experiment.open',
  )
  add(
    'experiment.list',
    'experiments',
    'table',
    'F-PRJ-06',
    () => store.openDocument('experiments'),
    'workspace.open',
  )
  add(
    'observation.new',
    'newObservation',
    'camera_add',
    'F-PRJ-03',
    () => {
      store.dialog = 'observation'
    },
    'experiment.open',
  )
  add(
    'observation.edit',
    'editObservation',
    'settings',
    'F-PRJ-03',
    () => {
      store.dialog = 'editObservation'
    },
    'observation.open',
  )
  add(
    'observation.list',
    'observations',
    'table',
    'F-PRJ-06',
    () => store.openDocument('observations'),
    'workspace.open',
  )
  for (const [kind, title] of [
    ['raster', 'importRaster'],
    ['table', 'importTable'],
    ['pointcloud', 'importCloud'],
  ] as const)
    add(
      `data.${kind}`,
      title,
      'document_add',
      'F-PRJ-05',
      () => store.importData(kind),
      'observation.open',
    )
  add(
    'data.catalog',
    'catalog',
    'folder',
    'F-DAT-01',
    () => store.openDocument('catalog'),
    'workspace.open',
  )
  add(
    'data.metadata',
    'metadata',
    'info',
    'F-DAT-01',
    () => store.openDocument('metadata'),
    'layer.selected',
  )
  add(
    'plot.template',
    'template',
    'grid',
    'F-PLT-01',
    () => {
      store.dialog = 'template'
    },
    'observation.open',
  )
  add(
    'plot.apply',
    'applyPlots',
    'copy',
    'F-PLT-02',
    () => {
      store.dialog = 'apply'
    },
    'observation.open',
  )
  add(
    'plot.autoLabel',
    'autoLabel',
    'wand',
    'F-PLT-03',
    () => {
      store.dialog = 'autoLabel'
    },
    'layer.raster',
  )
  add(
    'plot.field',
    'field',
    'add',
    'F-PLT-01',
    () => {
      store.dialog = 'field'
    },
    'observation.open',
  )
  for (const [id, title, icon] of [
    ['draw', 'manual', 'draw_shape'],
    ['rectangle', 'rectangle', 'square'],
    ['rotatedRectangle', 'rotatedRectangle', 'square'],
    ['modify', 'modify', 'edit'],
    ['translate', 'translate', 'arrow_move'],
    ['select', 'select', 'cursor'],
  ] as const)
    add(
      `plot.${id}`,
      title,
      icon,
      'F-PLT-04',
      () => {
        store.tool = id
        store.mapAction(id)
      },
      'observation.open',
    )
  add(
    'plot.snap',
    'snap',
    'select_object',
    'F-PLT-04',
    () => {
      store.snapping = !store.snapping
    },
    'observation.open',
  )
  add(
    'plot.remove',
    'remove',
    'delete',
    'F-PLT-04',
    () => store.mapAction('remove'),
    'selection.any',
    'Delete',
  )
  add('plot.undo', 'undo', 'arrow_undo', 'F-PLT-04', store.undo, 'editing.undo', 'Ctrl+Z')
  add('plot.redo', 'redo', 'arrow_redo', 'F-PLT-04', store.redo, 'editing.redo', 'Ctrl+Y')
  add(
    'plot.save',
    'savePlots',
    'save',
    'F-PLT-07',
    () => store.savePlots(),
    'observation.open',
    'Ctrl+S',
  )
  add(
    'plot.attributes',
    'attributes',
    'table',
    'F-PLT-05',
    () => store.openDocument('attributes'),
    'observation.open',
  )
  add(
    'plot.fields',
    'plotFields',
    'table',
    'F-PLT-05',
    () => {
      store.dialog = 'plotFields'
    },
    'observation.open',
  )
  add(
    'plot.batchEdit',
    'batchEdit',
    'edit',
    'F-PLT-05',
    () => {
      store.dialog = 'batchEdit'
    },
    'selection.any',
  )
  add(
    'plot.import',
    'importPlots',
    'document_arrow_up',
    'F-PLT-08',
    store.importPlots,
    'observation.open',
  )
  add(
    'plot.export',
    'exportPlots',
    'document_arrow_down',
    'F-PLT-08',
    () => {
      store.dialog = 'export'
    },
    'observation.open',
  )
  for (const [id, title, icon] of [
    ['pan', 'pan', 'hand_draw'],
    ['zoomIn', 'zoomIn', 'zoom_in'],
    ['zoomOut', 'zoomOut', 'zoom_out'],
    ['extent', 'extent', 'globe'],
    ['previous', 'previous', 'arrow_left'],
    ['next', 'next', 'arrow_right'],
    ['actualSize', 'actualSize', 'image'],
    ['identify', 'identify', 'info'],
    ['distance', 'distance', 'ruler'],
    ['area', 'area', 'ruler'],
  ] as const)
    add(
      `map.${id}`,
      title,
      icon,
      id === 'distance' || id === 'area' ? 'F-GEO-04' : 'F-GEO-01',
      () => store.mapAction(id),
      'workspace.open',
    )
  add(
    'map.goto',
    'goto',
    'location',
    'F-GEO-01',
    () => {
      store.dialog = 'goto'
    },
    'workspace.open',
  )
  add(
    'map.clear',
    'clearSelection',
    'dismiss',
    'F-GEO-03',
    () => {
      store.selectedIds = []
    },
    'selection.any',
  )
  add(
    'map.render',
    'render',
    'color',
    'F-GEO-05',
    () => {
      store.dialog = 'render'
    },
    'layer.raster',
  )
  add(
    'map.vectorStyle',
    'vectorStyle',
    'color',
    'F-GEO-06',
    () => {
      store.dialog = 'vectorStyle'
    },
    'observation.open',
  )
  add('system.theme', 'theme', 'weather_moon', 'F-APP-02', store.toggleTheme)
  add('system.layout', 'resetLayout', 'panel_left', 'F-APP-01', () => store.resetLayout())
  add('system.tasks', 'tasks', 'task_list_square_ltr', 'F-APP-05', () =>
    store.openDocument('tasks'),
  )
  add('system.about', 'about', 'info', 'F-SYS-02', () => {
    store.dialog = 'about'
  })
  add('system.licenses', 'licenses', 'document', 'F-SYS-11', () => {
    store.dialog = 'licenses'
  })
  const context = computed<Context>(() => ({
    'workspace.open': !!store.workspace.path,
    'experiment.open': !!store.experimentId,
    'observation.open': !!store.observationId,
    'layer.selected': !!store.datasetId,
    'layer.raster': store.activeDataset?.data.kind === 'raster',
    'selection.any': store.selectedIds.length > 0,
    'editing.undo': store.canUndo,
    'editing.redo': store.canRedo,
  }))
  const byId = Object.fromEntries(definitions.map((command) => [command.id, command]))
  byId['data.raster'].menu = ['data.raster', 'data.table', 'data.pointcloud']
  function enabled(command: Command) {
    return store.connected && command.flag !== 'hidden' && when(command.when, context.value)
  }
  async function execute(id: string) {
    const command = byId[id]
    if (command && enabled(command) && command.flag !== 'wip')
      await store.perform(async () => command.run())
  }
  function keydown(event: KeyboardEvent) {
    if ((event.target as HTMLElement)?.closest('input,textarea,[contenteditable=true]')) return
    const key = `${event.ctrlKey ? 'Ctrl+' : ''}${event.shiftKey ? 'Shift+' : ''}${event.key.length === 1 ? event.key.toUpperCase() : event.key}`
    const command = definitions.find((item) => item.shortcut === key)
    if (command && enabled(command)) {
      event.preventDefault()
      void execute(command.id)
    }
  }
  return { definitions, byId, enabled, execute, keydown }
}
