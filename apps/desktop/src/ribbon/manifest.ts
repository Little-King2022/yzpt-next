import { t, type TextKey } from '../app/i18n'

export type Size = 'large' | 'medium' | 'small'
export interface Item {
  cmd: string
  size: Size
}
export interface Group {
  id: string
  title: TextKey
  items: Item[]
  /** Higher priority groups shrink first. */
  priority: number
}
export interface Tab {
  id: string
  title: TextKey
  groups: Group[]
  contextual?: 'raster'
}
export type Column = { kind: 'large'; item: Item } | { kind: 'stack'; size: Size; items: Item[] }

const L = (cmd: string): Item => ({ cmd, size: 'large' })
const M = (cmd: string): Item => ({ cmd, size: 'medium' })
const S = (cmd: string): Item => ({ cmd, size: 'small' })
const group = (id: string, title: TextKey, items: Item[], priority = 1): Group => ({
  id,
  title,
  items,
  priority,
})

export const ribbon: Tab[] = [
  {
    id: 'home',
    title: 'home',
    groups: [
      group('trial', 'trial', [L('observation.new'), M('experiment.new'), M('data.raster')], 0),
      group(
        'navigation',
        'navigation',
        [
          L('map.pan'),
          L('map.extent'),
          M('map.zoomIn'),
          M('map.zoomOut'),
          M('map.goto'),
          M('map.rotate'),
          M('map.north'),
          S('map.previous'),
          S('map.next'),
          S('map.actualSize'),
        ],
        3,
      ),
      group('query', 'query', [L('plot.select'), M('map.identify'), M('map.clear')], 2),
      group('measure', 'measurement', [M('map.distance'), M('map.area')], 2),
    ],
  },
  {
    id: 'plot',
    title: 'plot',
    groups: [
      group(
        'generate',
        'generate',
        [L('plot.grid'), L('plot.autoLabel'), M('plot.apply'), M('plot.import')],
        0,
      ),
      group(
        'draw',
        'drawing',
        [M('plot.draw'), M('plot.rectangle'), M('plot.rotatedRectangle')],
        2,
      ),
      group(
        'edit',
        'editing',
        [
          L('plot.select'),
          M('plot.modify'),
          M('plot.translate'),
          M('plot.remove'),
          S('plot.snap'),
          S('plot.undo'),
          S('plot.redo'),
        ],
        2,
      ),
      group(
        'attributes',
        'attributesGroup',
        [L('view.attributes'), M('plot.batchEdit'), M('plot.fields')],
        3,
      ),
      group('save', 'saveGroup', [L('plot.save'), M('plot.export')], 1),
    ],
  },
  {
    id: 'preprocess',
    title: 'dataProcessing',
    groups: [
      group(
        'preprocessing',
        'preprocessing',
        [
          L('preprocess.plot_split'),
          L('preprocess.mosaic'),
          L('preprocess.convert'),
          L('preprocess.standardize'),
        ],
        0,
      ),
      group(
        'correction',
        'correction',
        [
          L('correction.radiometric'),
          L('correction.geometric'),
          L('correction.registration'),
          L('correction.atmospheric'),
        ],
        2,
      ),
      group(
        'spatial',
        'spatialTools',
        [
          L('preprocess.clip'),
          L('preprocess.reproject'),
          L('preprocess.resample'),
          L('preprocess.stack'),
        ],
        1,
      ),
    ],
  },
  {
    id: 'phenotyping',
    title: 'phenotyping',
    groups: [
      group(
        'phenotype-trial',
        'phenotypeTrialGroup',
        [L('phenotype.design'), L('phenotype.qc'), L('phenotype.results')],
        1,
      ),
      group(
        'phenotype-extract',
        'phenotypeExtractGroup',
        [L('phenotype.measure'), L('phenotype.height'), L('phenotype.models'), L('phenotype.pointcloud')],
        0,
      ),
      group(
        'phenotype-screen',
        'phenotypeScreenGroup',
        [L('phenotype.selection'), L('phenotype.analysis'), L('phenotype.rasterRegression')],
        2,
      ),
      group(
        'modelops',
        'modelopsGroup',
        [L('modelops.datasets'), L('modelops.training'), M('modelops.evaluation'), M('modelops.models')],
        2,
      ),
    ],
  },
  {
    id: 'view',
    title: 'view',
    groups: [
      group(
        'documents',
        'documents',
        [
          L('view.overview'),
          L('view.map'),
          M('view.attributes'),
          M('view.tasks'),
          M('view.catalog'),
        ],
        1,
      ),
      group('panels', 'panels', [M('view.explorer'), M('view.inspector')], 2),
      group('appearance', 'appearance', [M('system.theme'), M('system.layout')], 2),
    ],
  },
  {
    id: 'image',
    title: 'imageTab',
    contextual: 'raster',
    groups: [
      group(
        'display',
        'display',
        [L('layer.trueColor'), L('layer.falseColor'), M('layer.properties')],
        1,
      ),
      group('layer', 'layerGroup', [M('layer.zoom'), M('map.identify')], 2),
      group('compare', 'swipeCompare', [L('map.swipe')], 1),
    ],
  },
]

// Buttons always keep their label: groups shrink from large to labelled rows, then fold into a menu.
const shrink: Record<Size, Size[]> = {
  large: ['large', 'medium', 'medium'],
  medium: ['medium', 'medium', 'medium'],
  small: ['medium', 'medium', 'medium'],
}

/** Arrange a group's items into columns: large buttons alone, labelled rows in stacks of three. */
export function columns(items: Item[], level: number): Column[] {
  const result: Column[] = []
  for (const item of items) {
    const size = shrink[item.size][Math.min(level, 2)]
    const last = result.at(-1)
    if (size === 'large') result.push({ kind: 'large', item: { ...item, size } })
    else if (last?.kind === 'stack' && last.size === size && last.items.length < 3)
      last.items.push({ ...item, size })
    else result.push({ kind: 'stack', size, items: [{ ...item, size }] })
  }
  return result
}

export function groupWidth(group: Group, level: number) {
  if (level >= 3) return 62
  const content = columns(group.items, level).reduce(
    (sum, column) => sum + (column.kind === 'large' ? 60 : 104) + 2,
    12,
  )
  return Math.max(content, t(group.title).length * 13 + 24) + 1
}

/** Shrink groups (large → labelled rows → dropdown) until the tab fits. */
export function groupLevels(groups: Group[], width: number): number[] {
  const levels = groups.map(() => 0)
  const total = () => groups.reduce((sum, item, index) => sum + groupWidth(item, levels[index]), 0)
  const order = groups
    .map((_, index) => index)
    .sort((a, b) => groups[b].priority - groups[a].priority)
  for (let pass = 1; pass <= 3; pass++)
    for (const index of order)
      if (
        total() > width &&
        groupWidth(groups[index], pass) < groupWidth(groups[index], levels[index])
      )
        levels[index] = pass
  return levels
}
