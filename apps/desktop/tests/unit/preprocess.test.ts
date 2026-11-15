import { describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useWorkbench } from '../../src/stores/workbench'
import { useCommands } from '../../src/app/commands'
import { tools, defaults, validFields, type ToolId } from '../../src/app/tools'
import { History } from '../../src/app/history'
import { defaultTargetCrs, resolutionUnit } from '../../src/app/crs'
import { parsePoints, pointsCsv } from '../../src/app/controlPoints'

describe('M4 tool declarations', () => {
  it('defaults geographic input to recommended GK, then UTM, and preserves projected input', () => {
    const utm = {
      code: 'EPSG:32650',
      name: 'WGS 84 / UTM zone 50N',
      kind: 'projected_crs',
      recommended: true,
    }
    const gk = {
      code: 'EPSG:4548',
      name: 'CGCS2000 / 3-degree Gauss-Kruger CM 117E',
      kind: 'projected_crs',
      recommended: true,
    }
    expect(defaultTargetCrs('EPSG:4326', true, [utm, gk])).toBe(gk.code)
    expect(defaultTargetCrs('EPSG:4269', true, [utm])).toBe(utm.code)
    expect(defaultTargetCrs('EPSG:32650', false, [gk])).toBe('EPSG:32650')
    expect(defaultTargetCrs('EPSG:4326', true, [])).toBe('EPSG:4326')
    expect(resolutionUnit('degree')).toBe('°')
    expect(resolutionUnit('metre')).toBe('m')
    expect(resolutionUnit('US survey foot')).toBe('US survey foot')
  })
  it('validates every declared field and rejects invalid resolution and output', () => {
    for (const id of Object.keys(tools) as ToolId[]) {
      const values = defaults(id)
      if (id === 'convert') values.output_directory = 'D:/exports'
      expect(validFields(id, values), id).toBe(true)
    }
    expect(validFields('resample', { ...defaults('resample'), resolution: 0 })).toBe(false)
    expect(validFields('resample', { ...defaults('resample'), resolution: NaN })).toBe(false)
    expect(validFields('resample', { ...defaults('resample'), resampling: 'invalid' })).toBe(false)
    expect(validFields('convert', defaults('convert'))).toBe(false)
  })
  it('gates plot splitting on saved plots and a raster and honors correction flags', async () => {
    setActivePinia(createPinia())
    const store = useWorkbench(),
      commands = useCommands()
    store.connected = true
    const split = commands.byId['preprocess.plot_split']
    expect(commands.enabled(split)).toBe(false)
    store.workspace.path = 'E:/test'
    store.observationId = 'obs'
    expect(commands.enabled(split)).toBe(false)
    store.stats.obs = {
      observation_id: 'obs',
      plots: 1,
      plot_crops: 0,
      rasters: 1,
      tables: 0,
      pointclouds: 0,
    }
    store.datasets = [
      {
        id: 'image',
        name: 'image',
        code: '',
        parent_id: 'obs',
        data: {
          kind: 'raster',
          crs: 'EPSG:3857',
          size_bytes: 0,
          thumbnail_rel: '',
          observed_at: '',
        },
        created_at: '',
        updated_at: '',
      },
    ]
    expect(commands.enabled(split)).toBe(true)
    expect(split.featureId).toBe('F-PRE-04')
    for (const id of ['radiometric', 'geometric', 'registration']) {
      const command = commands.byId[`correction.${id}`]
      expect(command.flag).toBe('stub')
      await commands.execute(command.id)
      expect(store.dialog).toBe(`correction:${id}`)
    }
    store.dialog = null
    await commands.execute('correction.atmospheric')
    expect(store.dialog).toBeNull()
    expect(commands.byId['correction.atmospheric'].flag).toBe('wip')
  })
})
describe('control points', () => {
  it('round trips CSV and rejects malformed coordinates or duplicate IDs', () => {
    const points = [{ id: '1', src_x: -1.25, src_y: 0, dst_x: 100, dst_y: 40 }]
    expect(parsePoints(pointsCsv(points))).toEqual(points)
    expect(() => parsePoints('id,src_x,src_y,dst_x,dst_y\n1,x,0,0,0')).toThrow()
    expect(() => parsePoints('id,src_x,src_y,dst_x,dst_y\n1,1,0,0,0\n1,2,0,0,0')).toThrow()
  })
  it('undoes additions, inline edits and removal with independent snapshots', () => {
    const history = new History(parsePoints('id,src_x,src_y,dst_x,dst_y'))
    history.push([{ id: '1', src_x: 1, src_y: 2, dst_x: 3, dst_y: 4 }])
    history.push([{ id: '1', src_x: 99, src_y: 2, dst_x: 3, dst_y: 4 }])
    history.push([])
    expect(history.undo()[0].src_x).toBe(99)
    expect(history.undo()[0].src_x).toBe(1)
    expect(history.undo()).toEqual([])
    expect(history.redo()[0].src_x).toBe(1)
  })
})
