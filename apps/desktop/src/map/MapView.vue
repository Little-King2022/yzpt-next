<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import Map from 'ol/Map'
import View from 'ol/View'
import Feature from 'ol/Feature'
import GeoJSON from 'ol/format/GeoJSON'
import VectorLayer from 'ol/layer/Vector'
import TileLayer from 'ol/layer/Tile'
import VectorSource from 'ol/source/Vector'
import XYZ from 'ol/source/XYZ'
import { Draw, Modify, Select, Snap, Translate, DragBox } from 'ol/interaction'
import { createBox } from 'ol/interaction/Draw'
import type Interaction from 'ol/interaction/Interaction'
import type Geometry from 'ol/geom/Geometry'
import Polygon from 'ol/geom/Polygon'
import LineString from 'ol/geom/LineString'
import { Fill, Stroke, Style, Text } from 'ol/style'
import { fromLonLat, toLonLat, transformExtent } from 'ol/proj'
import { register } from 'ol/proj/proj4'
import proj4 from 'proj4'
import { getArea, getLength } from 'ol/sphere'
import { shiftKeyOnly } from 'ol/events/condition'
import { ElMessageBox } from 'element-plus'
import type ImageTile from 'ol/ImageTile'
import type { components } from '../api/schema'
import { api, authorizedFetch, backendUrl, unwrap } from '../api/client'
import { useWorkbench, type Collection } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { withoutNullIds } from './geojson'
import { rotatedRectangleRing } from './geometry'

const store = useWorkbench(),
  host = ref<HTMLElement>(),
  measurement = ref(''),
  identifyResult = ref('')
const drawingStage = ref('')
const mapLoading = ref(false)
async function drop(event: DragEvent) {
  if (!store.observationId || !event.dataTransfer) return
  for (const file of Array.from(event.dataTransfer.files)) {
    const path = await window.yzpt.dialogs.dropped(file)
    if (!path) continue
    if (/\.(shp|gpkg|geojson)$/i.test(path))
      unwrap(
        await api().POST('/api/v1/plots:import', {
          body: { path, observation_id: store.observationId },
        }),
      )
    else
      unwrap(
        await api().POST('/api/v1/datasets:import', {
          body: {
            path,
            observation_id: store.observationId,
            kind: /\.(csv|tsv|xlsx)$/i.test(path)
              ? 'table'
              : /\.(txt|xyz|las|laz)$/i.test(path)
                ? 'pointcloud'
                : 'raster',
          },
        }),
      )
  }
}
const source = new VectorSource(),
  pendingSource = new VectorSource(),
  measureSource = new VectorSource()
const previewSource = new VectorSource()
const format = new GeoJSON()
const palette = ['#20866a', '#2c79a0', '#b37c23', '#8e66a6', '#d56c59', '#738f3c']
function plotStyle(
  feature: Feature<Geometry> | { get(name: string): unknown; getId(): string | number | undefined },
) {
  const selected = store.selectedIds.includes(String(feature.getId()))
  let color = store.vectorStyle.color
  const value = feature.get(store.vectorStyle.field)
  if (store.vectorStyle.mode === 'categorized') {
    const hash = String(value || '')
      .split('')
      .reduce((sum, c) => sum + c.charCodeAt(0), 0)
    color = palette[hash % palette.length]
  }
  if (store.vectorStyle.mode === 'graduated') {
    const numbers = source
      .getFeatures()
      .map((f) => Number(f.get(store.vectorStyle.field)))
      .filter(Number.isFinite)
      .sort((a, b) => a - b)
    const rank = numbers.filter((v) => v < Number(value)).length / Math.max(numbers.length, 1)
    color = ['#c6dcb2', '#a0c88a', '#76ae65', '#428d4d', '#22653f'][
      Math.min(4, Math.floor(rank * 5))
    ]
  }
  return new Style({
    fill: new Fill({ color: color + (selected ? '90' : '30') }),
    stroke: new Stroke({ color: selected ? '#ebaf32' : color, width: selected ? 3 : 1.5 }),
    text: new Text({
      text: store.vectorStyle.label ? String(feature.get(store.vectorStyle.label) || '') : '',
      font: '11px "Segoe UI", "Microsoft YaHei UI"',
      fill: new Fill({ color: '#173d32' }),
      stroke: new Stroke({ color: '#ffffff', width: 3 }),
      overflow: false,
    }),
  })
}
const plotLayer = new VectorLayer({ source, style: (feature) => plotStyle(feature) })
const pendingLayer = new VectorLayer({
  source: pendingSource,
  style: new Style({
    fill: new Fill({ color: '#f2ae3d40' }),
    stroke: new Stroke({ color: '#d99421', width: 2, lineDash: [6, 4] }),
  }),
})
const measureLayer = new VectorLayer({
  source: measureSource,
  style: new Style({
    stroke: new Stroke({ color: '#d99421', width: 2 }),
    fill: new Fill({ color: '#d9942130' }),
  }),
})
const previewLayer = new VectorLayer({ source: previewSource, style: pendingLayer.getStyle() })
let map: Map,
  select: Select,
  active: Interaction[] = [],
  rasterLayers: TileLayer<XYZ>[] = []
let viewHistory: { center: number[]; resolution: number }[] = [],
  viewIndex = -1,
  historyNavigation = false
let observer: ResizeObserver
let viewSaveTimer: ReturnType<typeof setTimeout>

async function ensureProjection(crs: string) {
  if (!['EPSG:3857', 'EPSG:4326'].includes(crs)) {
    const result = unwrap(
      await api().GET('/api/v1/crs/{code}', { params: { path: { code: crs } } }),
    )
    proj4.defs(crs, result.definition)
    register(proj4)
  }
}
async function loadPlots() {
  const snapshot = store.collection
  const data = structuredClone(snapshot)
  await ensureProjection(data.crs)
  if (store.collection !== snapshot) return
  const wasEmpty = source.getFeatures().length === 0
  source.clear()
  const features = format.readFeatures(withoutNullIds(data), {
    dataProjection: data.crs,
    featureProjection: 'EPSG:3857',
  })
  features.forEach((feature, index) => {
    const value = data.features[index]
    feature.setId(String(value.id || value.properties?._key || crypto.randomUUID()))
  })
  source.addFeatures(features)
  if (wasEmpty && features.length && !Object.keys(store.mapView).length)
    map.getView().fit(source.getExtent()!, { padding: [50, 50, 50, 50], maxZoom: 23 })
  syncSelection()
}
function capture() {
  const collection = format.writeFeaturesObject(source.getFeatures(), {
    dataProjection: store.collection.crs,
    featureProjection: 'EPSG:3857',
  }) as unknown as Collection
  collection.crs = store.collection.crs
  collection.revision = store.collection.revision
  const persistedIds = new Set(
    store.collection.features.map((feature) => feature.id).filter(Boolean),
  )
  collection.features.forEach((feature) => {
    if (!persistedIds.has(feature.id)) {
      feature.properties = { ...feature.properties, _key: feature.id }
      delete feature.id
    }
  })
  store.edited(collection)
}
function syncSelection() {
  select?.getFeatures().clear()
  source.getFeatures().forEach((feature) => {
    if (store.selectedIds.includes(String(feature.getId()))) select?.getFeatures().push(feature)
  })
  plotLayer.changed()
}
function clearTool() {
  active.forEach((interaction) => map.removeInteraction(interaction))
  active = []
  measureSource.clear()
  measurement.value = ''
  identifyResult.value = ''
  previewSource.clear()
  drawingStage.value = ''
}
function cancelDrawing(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    active.forEach((interaction) => {
      if (interaction instanceof Draw) interaction.abortDrawing()
    })
    previewSource.clear()
    drawingStage.value = store.tool === 'rotatedRectangle' ? t('rectangleStart') : ''
  }
}
function activate(interaction: Interaction) {
  map.addInteraction(interaction)
  active.push(interaction)
}
function action(name: string, params?: unknown) {
  if (name === 'zoomIn' || name === 'zoomOut') {
    map.getView().animate({
      zoom: (map.getView().getZoom() || 2) + (name === 'zoomIn' ? 1 : -1),
      duration: 180,
    })
    return
  }
  if (name === 'extent') {
    const dataset =
      store.activeDataset || store.datasets.find((item) => item.data.kind === 'raster')
    if (dataset?.data.bbox)
      map.getView().fit(transformExtent(dataset.data.bbox, 'EPSG:4326', 'EPSG:3857'), {
        padding: [40, 40, 40, 40],
        maxZoom: 23,
      })
    else if (source.getFeatures().length)
      map.getView().fit(source.getExtent()!, { padding: [40, 40, 40, 40] })
    return
  }
  if (name === 'actualSize') {
    const resolution = store.activeDataset?.data.meta?.resolution?.[0]
    if (resolution) map.getView().setResolution(Number(resolution))
    return
  }
  if (name === 'goto') {
    const point = params as number[]
    map
      .getView()
      .animate({ center: fromLonLat(point), zoom: Math.max(16, map.getView().getZoom() || 2) })
    return
  }
  if (name === 'previous' || name === 'next') {
    const next = viewIndex + (name === 'previous' ? -1 : 1)
    if (next >= 0 && next < viewHistory.length) {
      viewIndex = next
      historyNavigation = true
      map.getView().setCenter(viewHistory[next].center)
      map.getView().setResolution(viewHistory[next].resolution)
    }
    return
  }
  if (name === 'remove') {
    void store.perform(async () => {
      try {
        await ElMessageBox.confirm(
          `${t('deleteConfirm')} ${store.selectedIds.length} ${t('plot')}？`,
          t('confirm'),
          { confirmButtonText: t('remove'), cancelButtonText: t('cancel') },
        )
      } catch {
        return
      }
      source
        .getFeatures()
        .filter((feature) => store.selectedIds.includes(String(feature.getId())))
        .forEach((feature) => source.removeFeature(feature))
      store.selectedIds = []
      capture()
    })
    return
  }
  clearTool()
  store.tool = name
  select.setActive(name === 'select' || name === 'modify' || name === 'translate')
  if (['draw', 'rectangle', 'rotatedRectangle'].includes(name)) {
    const draw = new Draw({
      source,
      type:
        name === 'rectangle' ? 'Circle' : name === 'rotatedRectangle' ? 'LineString' : 'Polygon',
      maxPoints: name === 'rotatedRectangle' ? 3 : undefined,
      minPoints: name === 'rotatedRectangle' ? 3 : undefined,
      geometryFunction: name === 'rectangle' ? createBox() : undefined,
    })
    if (name === 'rotatedRectangle') {
      drawingStage.value = t('rectangleStart')
      draw.on('drawstart', ({ feature }) => {
        feature.getGeometry()!.on('change', (event) => {
          const points = (event.target as LineString).getCoordinates()
          drawingStage.value = t(points.length < 3 ? 'rectangleDirection' : 'rectangleWidth')
          previewSource.clear()
          const ring = rotatedRectangleRing(points)
          if (ring) previewSource.addFeature(new Feature(new Polygon([ring])))
        })
      })
      draw.on('drawabort', () => previewSource.clear())
    }
    draw.on('drawend', ({ feature }) => {
      if (name === 'rotatedRectangle') {
        const ring = rotatedRectangleRing((feature.getGeometry() as LineString).getCoordinates())
        previewSource.clear()
        drawingStage.value = t('rectangleStart')
        if (!ring) {
          // Draw dispatches drawend before inserting into source.
          setTimeout(() => source.removeFeature(feature), 0)
          return
        }
        feature.setGeometry(new Polygon([ring]))
      }
      feature.setId(crypto.randomUUID())
      feature.setProperties({ source: 'manual', field_id: store.fieldId, variety: '' })
      store.selectedIds = [String(feature.getId())]
      setTimeout(capture, 0)
    })
    activate(draw)
  } else if (name === 'modify') {
    const modify = new Modify({ features: select.getFeatures() })
    modify.on('modifyend', capture)
    activate(modify)
  } else if (name === 'translate') {
    const translate = new Translate({ features: select.getFeatures() })
    translate.on('translateend', capture)
    activate(translate)
  } else if (name === 'distance' || name === 'area') {
    const draw = new Draw({
      source: measureSource,
      type: name === 'area' ? 'Polygon' : 'LineString',
    })
    draw.on('drawend', ({ feature }) => {
      const geometry = feature.getGeometry()!
      measurement.value = `${t(name === 'area' ? 'areaMeasure' : 'distanceM')}  ${(name === 'area' ? getArea(geometry) : getLength(geometry)).toFixed(2)}`
    })
    activate(draw)
  }
  if (
    store.snapping &&
    ['draw', 'rectangle', 'rotatedRectangle', 'modify', 'translate'].includes(name)
  )
    activate(new Snap({ source }))
}
function loadRasters() {
  const previous = rasterLayers.slice()
  previous.forEach((layer) => map.removeLayer(layer))
  rasterLayers = []
  for (const record of store.datasets
    .filter((item) => item.data.kind === 'raster')
    .slice()
    .reverse()) {
    const style: Partial<components['schemas']['LayerStyle']> = record.data.style || {},
      bands = (style.bands || [1]).join(',')
    const url = `${backendUrl(`/api/v1/tiles/${record.id}/{z}/{x}/{y}.png`)}?bands=${bands}&stretch=${style.stretch || 'percentile'}${style.colormap ? `&colormap=${style.colormap}` : ''}`
    const existing = previous.find(
      (layer) => layer.get('datasetId') === record.id && layer.get('rasterUrl') === url,
    )
    if (existing) {
      existing.setVisible(style.visible !== false)
      existing.setOpacity(style.opacity ?? 1)
      map.getLayers().insertAt(rasterLayers.length, existing)
      rasterLayers.push(existing)
      continue
    }
    const tileSource = new XYZ({
      url,
      maxZoom: 26,
      crossOrigin: 'anonymous',
      tileLoadFunction: (tile, url) => {
        void authorizedFetch(url.replace(backendUrl(''), ''))
          .then(async (response) => {
            if (response.status === 204) {
              ;((tile as ImageTile).getImage() as HTMLImageElement).src =
                'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs='
              return
            }
            if (!response.ok) throw new Error('tile error')
            const object = URL.createObjectURL(await response.blob()),
              image = (tile as ImageTile).getImage() as HTMLImageElement
            image.onload = () => URL.revokeObjectURL(object)
            image.onerror = () => URL.revokeObjectURL(object)
            image.src = object
          })
          .catch(() => tile.setState(3))
      },
    })
    const layer = new TileLayer({
      source: tileSource,
      cacheSize: 128,
      visible: style.visible !== false,
      opacity: style.opacity ?? 1,
    })
    layer.set('datasetId', record.id)
    layer.set('rasterUrl', url)
    map.getLayers().insertAt(rasterLayers.length, layer)
    rasterLayers.push(layer)
  }
  previous
    .filter((layer) => !rasterLayers.includes(layer))
    .forEach((layer) => {
      layer.getSource()?.clear()
      layer.getSource()?.dispose()
      layer.dispose()
    })
}
watch(
  () => store.observationId,
  () => {
    if (map) {
      clearTimeout(viewSaveTimer)
      viewHistory = []
      viewIndex = -1
      action('pan')
    }
  },
)
watch(
  () => store.collection,
  () => {
    if (map) void store.perform(loadPlots)
  },
)
watch(() => store.selectedIds, syncSelection, { deep: true })
watch(
  () => store.vectorStyle,
  () => {
    plotLayer.changed()
    void store.perform(store.persistView)
  },
  { deep: true },
)
watch(
  () => store.snapping,
  () => action(store.tool),
)
watch(
  () => store.pending,
  async (pending) => {
    pendingSource.clear()
    if (pending) {
      await ensureProjection(pending.crs)
      pendingSource.addFeatures(
        format.readFeatures(withoutNullIds(pending), {
          dataProjection: pending.crs,
          featureProjection: 'EPSG:3857',
        }),
      )
      if (pending.features.length)
        map.getView().fit(pendingSource.getExtent()!, { padding: [50, 50, 50, 50], maxZoom: 23 })
    }
  },
)
watch(
  () => store.datasets,
  () => {
    if (map) loadRasters()
  },
  { deep: true },
)
watch(
  () => store.datasetId,
  () => {
    if (map) {
      if (
        !store.collection.features.length &&
        store.activeDataset?.data.kind === 'raster' &&
        store.activeDataset.data.crs
      )
        store.collection = { ...store.collection, crs: store.activeDataset.data.crs }
      action('extent')
      void store.perform(store.persistView)
    }
  },
)
onMounted(() => {
  map = new Map({
    target: host.value,
    layers: [plotLayer, pendingLayer, measureLayer, previewLayer],
    view: new View({ center: [0, 0], zoom: 2, maxZoom: 27 }),
  })
  map.on('loadstart', () => {
    mapLoading.value = true
  })
  map.on('loadend', () => {
    mapLoading.value = false
  })
  map.on('rendercomplete', () => {
    performance.clearMarks('yzpt:map-ready')
    performance.mark('yzpt:map-ready')
  })
  if (store.mapView.center && store.mapView.resolution) {
    map.getView().setCenter(store.mapView.center)
    map.getView().setResolution(store.mapView.resolution)
  }
  select = new Select({ layers: [plotLayer], style: undefined, hitTolerance: 5 })
  map.addInteraction(select)
  select.on('select', () => {
    store.selectedIds = select
      .getFeatures()
      .getArray()
      .map((feature) => String(feature.getId()))
  })
  const box = new DragBox({ condition: shiftKeyOnly })
  map.addInteraction(box)
  box.on('boxend', () => {
    const ids: string[] = []
    source.forEachFeatureIntersectingExtent(box.getGeometry().getExtent(), (feature) => {
      ids.push(String(feature.getId()))
    })
    store.selectedIds = ids
  })
  map.on('pointermove', (event) => {
    const [lon, lat] = toLonLat(event.coordinate)
    store.coordinate = `${lon.toFixed(6)}, ${lat.toFixed(6)}`
  })
  map.on('singleclick', (event) => {
    if (store.tool === 'identify' && store.datasetId)
      void store.perform(async () => {
        const [lon, lat] = toLonLat(event.coordinate)
        const result = unwrap(
          await api().GET('/api/v1/datasets/{identifier}/identify', {
            params: { path: { identifier: store.datasetId }, query: { lon, lat } },
          }),
        )
        identifyResult.value = `${t('bands')}  ${result.values.map((value) => (value == null ? '—' : Number(value).toFixed(3))).join(' · ')}`
      })
  })
  map.on('moveend', () => {
    const view = map.getView(),
      resolution = view.getResolution() || 1
    store.scale = `1:${Math.round(resolution * 3779.5276).toLocaleString()}`
    if (!historyNavigation) {
      viewHistory = viewHistory.slice(0, viewIndex + 1)
      viewHistory.push({ center: view.getCenter()!.slice(), resolution })
      if (viewHistory.length > 100) viewHistory.shift()
      viewIndex = viewHistory.length - 1
    }
    historyNavigation = false
    clearTimeout(viewSaveTimer)
    viewSaveTimer = setTimeout(() => {
      store.mapView = { center: view.getCenter(), resolution }
      void store.perform(store.persistView)
    }, 650)
  })
  store.mapAction = action
  loadRasters()
  void store.perform(loadPlots)
  observer = new ResizeObserver(() => map.updateSize())
  observer.observe(host.value!)
  window.addEventListener('keydown', cancelDrawing)
})
onUnmounted(() => {
  clearTimeout(viewSaveTimer)
  observer.disconnect()
  map.setTarget(undefined)
  store.mapAction = () => {}
  window.removeEventListener('keydown', cancelDrawing)
})
</script>
<template>
  <div class="map-document" @dragover.prevent @drop.prevent="store.perform(() => drop($event))">
    <div ref="host" class="map-canvas" :aria-busy="mapLoading" />
    <div v-if="!store.datasets.length && !store.collection.features.length" class="map-empty">
      <Icon name="map" :size="48" />
      <h3>{{ t('emptyRaster') }}</h3>
      <button
        class="primary"
        :disabled="!store.observationId"
        @click="store.perform(() => store.importData('raster'))"
      >
        {{ t('importRaster') }}
      </button>
    </div>
    <div class="map-coordinate-label">EPSG:3857</div>
    <div v-if="measurement || identifyResult || drawingStage" class="map-result">
      {{ measurement || identifyResult || drawingStage }}
    </div>
  </div>
</template>
