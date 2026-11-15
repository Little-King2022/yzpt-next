// SPDX-License-Identifier: AGPL-3.0-only
import type { TextKey } from '../app/i18n'
export interface Group {
  id: string
  title: TextKey
  commands: string[]
  priority: number
}
export interface Tab {
  id: string
  title: TextKey
  groups: Group[]
}
const group = (id: string, title: TextKey, commands: string[], priority = 1): Group => ({
  id,
  title,
  commands,
  priority,
})
export const ribbon: Tab[] = [
  {
    id: 'home',
    title: 'home',
    groups: [
      group(
        'navigation',
        'navigation',
        [
          'map.pan',
          'map.zoomIn',
          'map.zoomOut',
          'map.extent',
          'map.previous',
          'map.next',
          'map.actualSize',
          'map.goto',
        ],
        3,
      ),
      group('query', 'query', ['map.identify', 'plot.select', 'map.clear']),
      group('measure', 'measurement', ['map.distance', 'map.area'], 2),
      group('display', 'display', ['map.render', 'map.vectorStyle', 'plot.attributes']),
    ],
  },
  {
    id: 'project',
    title: 'project',
    groups: [
      group('workspace', 'workspace', ['project.new', 'project.open', 'project.properties']),
      group('experiment', 'experiment', ['experiment.new', 'experiment.edit', 'experiment.list']),
      group('observation', 'observation', [
        'observation.new',
        'observation.edit',
        'observation.list',
      ]),
      group('input', 'input', ['data.raster', 'data.table', 'data.pointcloud'], 2),
    ],
  },
  {
    id: 'plot',
    title: 'plot',
    groups: [
      group('create', 'creation', ['plot.template', 'plot.apply', 'plot.field']),
      group('label', 'annotation', [
        'plot.autoLabel',
        'plot.draw',
        'plot.rectangle',
        'plot.rotatedRectangle',
      ]),
      group(
        'edit',
        'editing',
        [
          'plot.select',
          'plot.modify',
          'plot.translate',
          'plot.snap',
          'plot.remove',
          'plot.undo',
          'plot.redo',
          'plot.save',
          'plot.attributes',
          'plot.fields',
          'plot.batchEdit',
        ],
        3,
      ),
      group('exchange', 'exchange', ['plot.import', 'plot.export'], 2),
    ],
  },
  {
    id: 'data',
    title: 'data',
    groups: [
      group('input', 'input', ['data.raster', 'data.table', 'data.pointcloud', 'plot.import']),
      group('catalog', 'catalog', ['data.catalog', 'data.metadata']),
    ],
  },
  {
    id: 'system',
    title: 'system',
    groups: [
      group('appearance', 'appearance', ['system.theme', 'system.layout']),
      group('tasks', 'tasks', ['system.tasks']),
      group('about', 'about', ['system.about', 'system.licenses']),
    ],
  },
]
export function groupLevels(groups: Group[], width: number): number[] {
  const levels = groups.map(() => 0)
  const size = (group: Group, level: number) =>
    level === 0
      ? Math.max(100, group.commands.length * 64)
      : level === 1
        ? Math.max(100, Math.ceil(group.commands.length / 2) * 110)
        : level === 2
          ? group.commands.length * 32
          : 88
  const total = () => groups.reduce((sum, group, i) => sum + size(group, levels[i]) + 12, 0)
  const order = groups.map((_, i) => i).sort((a, b) => groups[b].priority - groups[a].priority)
  for (let pass = 1; pass <= 3; pass++)
    for (const index of order) if (total() > width) levels[index] = pass
  return levels
}
