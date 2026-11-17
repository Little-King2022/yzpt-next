import Projection from 'ol/proj/Projection'
import { addProjection, addCoordinateTransforms, fromLonLat, toLonLat } from 'ol/proj'
import TileLayer from 'ol/layer/Tile'
import XYZ from 'ol/source/XYZ'

export const basemapModes = ['none', 'road', 'satellite', 'hybrid'] as const
export type BasemapMode = (typeof basemapModes)[number]
export const basemapStorageKey = 'yzpt.map.basemap.v1'
export function basemapMode(value: string | null): BasemapMode {
  return basemapModes.includes(value as BasemapMode) ? (value as BasemapMode) : 'none'
}

// GCJ-02 is a display offset only. Never apply it to stored datasets or plot geometry.
export function wgsToGcj([lon, lat]: number[]): number[] {
  if (lon < 72.004 || lon > 137.8347 || lat < 0.8293 || lat > 55.8271) return [lon, lat]
  const x = lon - 105,
    y = lat - 35,
    pi = Math.PI
  let dy = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x))
  let dx = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x))
  const common = ((20 * Math.sin(6 * x * pi) + 20 * Math.sin(2 * x * pi)) * 2) / 3
  dy +=
    common +
    ((20 * Math.sin(y * pi) + 40 * Math.sin((y * pi) / 3)) * 2) / 3 +
    ((160 * Math.sin((y * pi) / 12) + 320 * Math.sin((y * pi) / 30)) * 2) / 3
  dx +=
    common +
    ((20 * Math.sin(x * pi) + 40 * Math.sin((x * pi) / 3)) * 2) / 3 +
    ((150 * Math.sin((x * pi) / 12) + 300 * Math.sin((x * pi) / 30)) * 2) / 3
  const rad = (lat * pi) / 180,
    magic = 1 - 0.006693421622965943 * Math.sin(rad) ** 2
  const root = Math.sqrt(magic)
  return [
    lon + (dx * 180) / ((6378245 / root) * Math.cos(rad) * pi),
    lat + (dy * 180) / (((6378245 * (1 - 0.006693421622965943)) / (magic * root)) * pi),
  ]
}
export function gcjToWgs(coordinate: number[]): number[] {
  let result = coordinate.slice()
  for (let i = 0; i < 8; i++) {
    const shifted = wgsToGcj(result)
    const dx = shifted[0] - coordinate[0],
      dy = shifted[1] - coordinate[1]
    result = [result[0] - dx, result[1] - dy]
    if (Math.max(Math.abs(dx), Math.abs(dy)) < 1e-9) break
  }
  return result
}

const halfWorld = 20037508.342789244
export const amapProjection = new Projection({
  code: 'AMAP:GCJ02',
  units: 'm',
  extent: [-halfWorld, -halfWorld, halfWorld, halfWorld],
})
addProjection(amapProjection)
addCoordinateTransforms(
  'EPSG:3857',
  amapProjection,
  (point) => fromLonLat(wgsToGcj(toLonLat(point))),
  (point) => fromLonLat(gcjToWgs(toLonLat(point))),
)

export function createBasemapLayers(onError: () => void) {
  const make = (host: string, style: number, zIndex: number) => {
    const source = new XYZ({
      url: `https://${host}0{1-4}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=${style}&x={x}&y={y}&z={z}`,
      projection: amapProjection,
      maxZoom: 18,
      crossOrigin: 'anonymous',
      wrapX: false,
      reprojectionErrorThreshold: 0.1,
    })
    source.on('tileloaderror', onError)
    return new TileLayer({ source, visible: false, zIndex })
  }
  const road = make('webrd', 7, -30),
    satellite = make('webst', 6, -30),
    labels = make('webst', 8, -29)
  return {
    layers: [road, satellite, labels],
    select(mode: BasemapMode) {
      road.setVisible(mode === 'road')
      satellite.setVisible(mode === 'satellite' || mode === 'hybrid')
      labels.setVisible(mode === 'hybrid')
    },
    retry() {
      for (const layer of [road, satellite, labels])
        if (layer.getVisible()) layer.getSource()!.refresh()
    },
    dispose() {
      for (const layer of [road, satellite, labels]) {
        layer.getSource()!.dispose()
        layer.dispose()
      }
    },
  }
}
