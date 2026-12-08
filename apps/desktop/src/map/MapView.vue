<script setup lang="ts">
import { formatShortcut } from '../app/shortcuts'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  DropdownMenuContent,
  DropdownMenuItemIndicator,
  DropdownMenuPortal,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuRoot,
  DropdownMenuTrigger,
} from 'reka-ui'
import Map from 'ol/Map'
import { unByKey } from 'ol/Observable'
import View from 'ol/View'
import Feature from 'ol/Feature'
import GeoJSON from 'ol/format/GeoJSON'
import VectorLayer from 'ol/layer/Vector'
import TileLayer from 'ol/layer/Tile'
import VectorSource from 'ol/source/Vector'
import XYZ from 'ol/source/XYZ'
import { Draw, Modify, Select, Snap, Translate, DragBox } from 'ol/interaction'
import { defaults as defaultInteractions } from 'ol/interaction/defaults'
import { createBox } from 'ol/interaction/Draw'
import { ScaleLine } from 'ol/control'
import type Interaction from 'ol/interaction/Interaction'
import type Geometry from 'ol/geom/Geometry'
import type { FeatureLike } from 'ol/Feature'
import Polygon from 'ol/geom/Polygon'
import LineString from 'ol/geom/LineString'
import Point from 'ol/geom/Point'
import { Fill, Stroke, Style, Text, Circle as CircleStyle } from 'ol/style'
import { fromLonLat, toLonLat, transformExtent } from 'ol/proj'
import { getWidth, getHeight } from 'ol/extent'
import { getArea, getLength } from 'ol/sphere'
import { shiftKeyOnly, noModifierKeys, primaryAction } from 'ol/events/condition'
import { ElMessage } from 'element-plus'
import type ImageTile from 'ol/ImageTile'
import type { components } from '../api/schema'
import { api, authorizedFetch, backendUrl, unwrap } from '../api/client'
import { useWorkbench, PLOT_LAYER, type Collection } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { t, format } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSelect from '../ui/YSelect.vue'
import { useWorkbenchMode } from '../stores/mode'
import { usePhenotypeView } from '../phenotyping/state'
import { MapRotation, clipSwipe } from './navigation'
import { withoutNullIds } from './geojson'
import { rotatedRectangleRing } from './geometry'
import { gridCells, gridFrame, gridFrameRing } from './grid'
import { categoryColors, quantileBreaks, graduatedColor, legend } from './style'
import { bandPresets } from './raster'
import { basemapMode, basemapStorageKey, createBasemapLayers } from './basemap'
import { ensureProjection } from '../app/pending'
import { showContextMenu, commandEntry } from '../app/contextMenu'
import { removePlots, plotCodes, copyText, fitPlots } from '../app/plotActions'

defineProps<{ attributesToggle?: boolean; attributesVisible?: boolean }>()
const emit = defineEmits<{ toggleAttributes: [] }>()
const attributesToggleButton = ref<HTMLButtonElement>()
function focusAttributesToggle() {
  attributesToggleButton.value?.focus({ preventScroll: true })
}
const store = useWorkbench(),
  phenotype = usePhenotypeView(),
  mode = useWorkbenchMode(),
  commands = useCommands(),
  host = ref<HTMLElement>(),
  scaleHost = ref<HTMLElement>(),
  measurement = ref(''),
  identifyResult = ref<{ x: number; y: number; values: string[] } | null>(null),
  mapLoading = ref(false),
  dragging = ref(false),
  rotatedClicks = ref(0)
const rotation = ref(0),
  rotationHeld = ref(false)
const swipe = ref(false),
  swipeFront = ref(''),
  swipeBack = ref('')
const swipeAxis = ref<'vertical' | 'horizontal'>('vertical'),
  swipePosition = ref(50)
const classic = computed(() => mode.mode === 'classic')
const basemap = ref(basemapMode(localStorage.getItem(basemapStorageKey)))
const basemapMenuOpen = ref(false)
const basemapOptions = computed(() => [
  { value: 'none', label: t('basemapNone') },
  { value: 'road', label: t('basemapRoad') },
  { value: 'satellite', label: t('basemapSatellite') },
  { value: 'hybrid', label: t('basemapHybrid') },
])
function selectBasemap(value: unknown) {
  if (typeof value === 'string') basemap.value = basemapMode(value)
}
const basemapFailed = ref(false)
const basemaps = createBasemapLayers(() => {
  if (basemap.value !== 'none') basemapFailed.value = true
})
basemaps.select(basemap.value)
watch(basemap, (value) => {
  basemapFailed.value = false
  basemaps.select(value)
  localStorage.setItem(basemapStorageKey, value)
})
function retryBasemap() {
  basemapFailed.value = false
  basemaps.retry()
}
const rasters = computed(() => store.datasets.filter((item) => item.data.kind === 'raster'))
const swipeActive = computed(
  () => classic.value && swipe.value && !!swipeFront.value && !!swipeBack.value,
)
const heading = computed(() => ((((-rotation.value * 180) / Math.PI) % 360) + 360) % 360)
const rotationInteraction = new MapRotation(
  () => classic.value && (rotationHeld.value || store.tool === 'rotate'),
)

function releaseRotation() {
  rotationHeld.value = false
  rotationInteraction.finish()
}
function blockedKeys(event: KeyboardEvent) {
  return (
    event.isComposing ||
    event.ctrlKey ||
    event.metaKey ||
    event.altKey ||
    !!(event.target as HTMLElement | null)?.closest(
      'input,textarea,select,[contenteditable],.context-menu,[role=dialog],[role=alertdialog],[data-own-keys]',
    ) ||
    !!document.querySelector('.el-overlay:not([style*="display: none"]),.y-overlay')
  )
}
function keyup(event: KeyboardEvent) {
  if (event.code === 'KeyV' || event.key.toLowerCase() === 'v') rotationHeld.value = false
}
function swipeMove(event: PointerEvent) {
  if (!(event.currentTarget as HTMLElement).hasPointerCapture(event.pointerId)) return
  const rect = host.value!.getBoundingClientRect()
  const position =
    swipeAxis.value === 'vertical'
      ? (event.clientX - rect.left) / rect.width
      : (event.clientY - rect.top) / rect.height
  swipePosition.value = Math.max(0, Math.min(100, position * 100))
}
function swipeDown(event: PointerEvent) {
  if (event.button !== 0) return
  ;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId)
  swipeMove(event)
}
function swipeKey(event: KeyboardEvent) {
  if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key))
    return
  event.preventDefault()
  event.stopPropagation()
  swipePosition.value =
    event.key === 'Home'
      ? 0
      : event.key === 'End'
        ? 100
        : Math.max(
            0,
            Math.min(
              100,
              swipePosition.value + (['ArrowLeft', 'ArrowUp'].includes(event.key) ? -2 : 2),
            ),
          )
}
function selectSwipe(side: 'front' | 'back', id: string) {
  if (side === 'front') {
    if (id === swipeBack.value) swipeBack.value = swipeFront.value
    swipeFront.value = id
  } else {
    if (id === swipeFront.value) swipeFront.value = swipeBack.value
    swipeBack.value = id
  }
}
/** Map z-index from the shared layer stack: 1 is the bottom layer; overlays stay above. */
function stackIndex(id: string) {
  const stack = store.layerStack,
    index = stack.indexOf(id)
  return index < 0 ? 0 : stack.length - index
}
function syncLayerOrder() {
  if (!map) return
  // Swipe exchanges the two compared slots so the front image is drawn above the back one,
  // while the plot layer keeps its place in the stack.
  const slots = [stackIndex(swipeFront.value), stackIndex(swipeBack.value)].sort((a, b) => a - b)
  rasterLayers.forEach((layer) => {
    const id = String(layer.get('datasetId'))
    const record = rasters.value.find((item) => item.id === id)
    layer.setVisible(
      swipeActive.value
        ? [swipeFront.value, swipeBack.value].includes(id)
        : record?.data.style?.visible !== false,
    )
    layer.setZIndex(
      swipeActive.value ? (id === swipeFront.value ? slots[1] : slots[0]) : stackIndex(id),
    )
  })
  plotLayer.setZIndex(stackIndex(PLOT_LAYER))
  map.render()
}
watch([swipeActive, swipeFront, swipeBack, () => store.layerStack], syncLayerOrder)
watch([swipePosition, swipeAxis], () => map?.render())
watch(
  () => rasters.value.map((item) => item.id),
  (ids) => {
    if (!ids.includes(swipeFront.value))
      swipeFront.value = ids.includes(store.datasetId) ? store.datasetId : ids[0] || ''
    if (!ids.includes(swipeBack.value) || swipeBack.value === swipeFront.value)
      swipeBack.value = ids.find((id) => id !== swipeFront.value) || ''
    if (ids.length < 2) swipe.value = false
  },
  { immediate: true },
)
watch(classic, () => releaseRotation())
const importing = computed(() =>
  store.running.filter(
    (job) => job.type === 'import' && job.params.observation_id === store.observationId,
  ),
)
function plotValue(id: string, fallback: unknown) {
  if (store.vectorStyle.field !== '__measurement') return fallback
  return phenotype.thematic?.observationId === store.observationId
    ? (phenotype.thematic.values[id] ?? null)
    : null
}
const thematicTitle = computed(() =>
  store.vectorStyle.field === '__measurement' &&
  phenotype.thematic?.observationId === store.observationId
    ? `${phenotype.thematic.label}${phenotype.thematic.unit ? ` / ${phenotype.thematic.unit}` : ''}`
    : '',
)
const legendEntries = computed(() =>
  store.vectorStyle.mode === 'single'
    ? []
    : legend(
        store.vectorStyle,
        store.collection.features.map((feature) =>
          plotValue(String(feature.id), feature.properties?.[store.vectorStyle.field]),
        ),
      ).map((entry) =>
        store.vectorStyle.field === '__measurement' &&
        store.vectorStyle.mode === 'categorized' &&
        entry.label === '—'
          ? { ...entry, color: '#9aa5a1' }
          : entry,
      ),
)

async function drop(event: DragEvent) {
  dragging.value = false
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
      await store.importPaths(
        [path],
        /\.(csv|tsv|xlsx)$/i.test(path)
          ? 'table'
          : /\.(txt|xyz|las|laz)$/i.test(path)
            ? 'pointcloud'
            : 'raster',
      )
  }
}

const source = new VectorSource(),
  pendingSource = new VectorSource(),
  measureSource = new VectorSource(),
  previewSource = new VectorSource(),
  gridSource = new VectorSource()
const geojson = new GeoJSON()
let categories = new globalThis.Map<string, string>(),
  breaks: number[] = []
function refreshClasses() {
  const values = store.collection.features.map((feature) =>
    plotValue(String(feature.id), feature.properties?.[store.vectorStyle.field]),
  )
  categories = categoryColors(values)
  if (store.vectorStyle.field === '__measurement') categories.set('', '#9aa5a1')
  breaks = quantileBreaks(values)
}
function hexAlpha(color: string, alpha: number) {
  const value = color.replace('#', '')
  const full =
    value.length === 3
      ? value
          .split('')
          .map((c) => c + c)
          .join('')
      : value.slice(0, 6)
  return `#${full}${Math.round(alpha * 255)
    .toString(16)
    .padStart(2, '0')}`
}
const labelText = new Text({
  font: '600 12px "Segoe UI Variable", "Segoe UI", "Microsoft YaHei UI", sans-serif',
  fill: new Fill({ color: '#ffffff' }),
  stroke: new Stroke({ color: 'rgba(0,0,0,0.6)', width: 2.5 }),
  overflow: true,
})
function plotStyle(feature: FeatureLike, resolution: number) {
  const selected = store.selectedIds.includes(String(feature.getId()))
  let color = store.vectorStyle.color || '#f2b705'
  const value = plotValue(String(feature.getId()), feature.get(store.vectorStyle.field))
  if (store.vectorStyle.mode === 'categorized')
    color = categories.get(value === undefined || value === null ? '' : String(value)) || color
  if (store.vectorStyle.mode === 'graduated') color = graduatedColor(value, breaks)
  const styles = [
    new Style({
      fill: new Fill({
        color: hexAlpha(color, selected ? 0.38 : store.vectorStyle.mode === 'single' ? 0.08 : 0.32),
      }),
      stroke: new Stroke({ color: 'rgba(0,0,0,0.45)', width: selected ? 4.5 : 3 }),
    }),
    new Style({
      stroke: new Stroke({ color: selected ? '#20e3ff' : color, width: selected ? 2.5 : 1.4 }),
    }),
  ]
  if (store.vectorStyle.label) {
    const extent = feature.getGeometry()?.getExtent()
    if (extent && Math.min(getWidth(extent), getHeight(extent)) / resolution > 26) {
      const text = feature.get(store.vectorStyle.label)
      if (text !== undefined && text !== null && text !== '') {
        const label = labelText.clone()
        label.setText(String(text))
        styles.push(new Style({ text: label }))
      }
    }
  }
  return styles
}
// Rasters and plots take z 1..n from the layer stack; transient overlays sit above them.
const OVERLAY_Z = 1000
const plotLayer = new VectorLayer({
  source,
  style: plotStyle,
  zIndex: 1,
  declutter: true,
  updateWhileInteracting: true,
})
const pendingKeep = new Style({
  fill: new Fill({ color: 'rgba(255,145,48,0.18)' }),
  stroke: new Stroke({ color: '#ff9130', width: 2, lineDash: [6, 4] }),
})
const pendingDrop = new Style({
  fill: new Fill({ color: 'rgba(120,120,120,0.06)' }),
  stroke: new Stroke({ color: 'rgba(200,200,200,0.55)', width: 1, lineDash: [2, 4] }),
})
const pendingLayer = new VectorLayer({
  source: pendingSource,
  zIndex: OVERLAY_Z + 1,
  style: (feature) => {
    const confidence = feature.get('confidence')
    return typeof confidence !== 'number' || confidence >= store.pendingThreshold
      ? pendingKeep
      : pendingDrop
  },
})
const sketchStyle = [
  new Style({
    fill: new Fill({ color: 'rgba(32,227,255,0.12)' }),
    stroke: new Stroke({ color: '#20e3ff', width: 2, lineDash: [6, 4] }),
  }),
]
const measureLayer = new VectorLayer({
  source: measureSource,
  zIndex: OVERLAY_Z + 3,
  style: new Style({
    stroke: new Stroke({ color: '#ffcf33', width: 2.5 }),
    fill: new Fill({ color: 'rgba(255,207,51,0.18)' }),
    image: new CircleStyle({ radius: 4, fill: new Fill({ color: '#ffcf33' }) }),
  }),
})
const previewLayer = new VectorLayer({
  source: previewSource,
  zIndex: OVERLAY_Z + 2,
  style: sketchStyle,
})
const gridLayer = new VectorLayer({
  source: gridSource,
  zIndex: OVERLAY_Z + 2,
  style: (feature) =>
    feature.get('frame')
      ? new Style({
          fill: new Fill({ color: 'rgba(32,227,255,0.03)' }),
          stroke: new Stroke({ color: '#20e3ff', width: 1.5, lineDash: [4, 4] }),
        })
      : new Style({
          fill: new Fill({ color: 'rgba(32,227,255,0.16)' }),
          stroke: new Stroke({ color: '#20e3ff', width: 1.4 }),
        }),
})
let map: Map,
  select: Select,
  active: Interaction[] = [],
  rasterLayers: TileLayer<XYZ>[] = []
let viewHistory: { center: number[]; resolution: number; rotation: number }[] = [],
  viewIndex = -1,
  historyNavigation = false
let observer: ResizeObserver
let viewSaveTimer: ReturnType<typeof setTimeout>
let needsInitialFit = true
let plotsLoaded: Promise<void> | undefined
let finishStartupFrame: (() => void) | undefined

function fitInitialView() {
  if (!needsInitialFit || !store.observationId) return
  // Overview and Agentic tabs can keep this map mounted with a zero-size viewport.
  // Wait until it is visible before consuming the observation's initial fit.
  if (!host.value?.clientWidth || !host.value.clientHeight) return
  if (
    store.datasets.some((item) => item.data.kind === 'raster' && item.data.bbox?.length) ||
    source.getFeatures().length
  ) {
    needsInitialFit = false
    action('extent')
  }
}

async function loadPlots() {
  const data = store.collection
  await ensureProjection(data.crs)
  if (store.collection !== data || !map?.getTarget()) return
  const wasEmpty = source.getFeatures().length === 0
  source.clear()
  const features = geojson.readFeatures(withoutNullIds(data), {
    dataProjection: data.crs,
    featureProjection: 'EPSG:3857',
  })
  features.forEach((feature, index) => {
    const value = data.features[index]
    feature.setId(String(value.id || value.properties?._key || crypto.randomUUID()))
  })
  refreshClasses()
  source.addFeatures(features)
  if (wasEmpty && features.length) fitInitialView()
  syncSelection()
}
async function prepareVisibleFrame(signal: AbortSignal) {
  if (!host.value?.clientWidth || !host.value.clientHeight) return
  await plotsLoaded
  if (signal.aborted || !host.value?.clientWidth || !host.value.clientHeight) return
  map.updateSize()
  fitInitialView()
  await new Promise<void>((resolve) => {
    const rendered = map.once('rendercomplete', finish)
    function finish() {
      unByKey(rendered)
      signal.removeEventListener('abort', finish)
      finishStartupFrame = undefined
      resolve()
    }
    finishStartupFrame = finish
    signal.addEventListener('abort', finish, { once: true })
    map.renderSync()
  })
}
defineExpose({ prepareVisibleFrame, focusAttributesToggle })
function capture() {
  const collection = geojson.writeFeaturesObject(source.getFeatures(), {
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
function contextmenu(event: MouseEvent) {
  if (store.tool === 'distance' || store.tool === 'area') {
    event.preventDefault()
    event.stopPropagation()
    finishMeasurement()
    return
  }
  if (!store.observationId) return
  const pixel = map.getEventPixel(event)
  const hit = map.forEachFeatureAtPixel(pixel, (feature) => feature, {
    layerFilter: (layer) => layer === plotLayer,
    hitTolerance: 4,
  })
  if (hit) {
    const id = String(hit.getId())
    if (!store.selectedIds.includes(id)) store.selectedIds = [id]
    const ids = store.selectedIds.slice(),
      codes = plotCodes(ids)
    showContextMenu(
      event,
      [
        { label: t('zoomToSelection'), icon: 'zoom_fit', run: () => fitPlots('selection') },
        commandEntry('view.attributes', { label: t('showInTable'), icon: 'table' }),
        commandEntry('plot.batchEdit'),
        {
          label: t('copyCode'),
          icon: 'copy',
          disabled: !codes.length,
          run: () => copyText(codes.join('\n')),
        },
        commandEntry('plot.modify', { divided: true }),
        commandEntry('plot.translate'),
        commandEntry('map.clear'),
        commandEntry('plot.remove', { divided: true, danger: true }),
      ],
      ids.length > 1 ? format('countSelected', ids.length) : codes[0] || t('plot'),
    )
    return
  }
  const [lon, lat] = toLonLat(map.getCoordinateFromPixel(pixel))
  const coordinate = `${lon.toFixed(6)}, ${lat.toFixed(6)}`
  showContextMenu(event, [
    commandEntry('map.extent'),
    {
      label: t('zoomToPlots'),
      icon: 'grid_dots',
      disabled: !store.collection.features.length,
      run: () => fitPlots('all'),
    },
    commandEntry('map.previous'),
    { label: t('copyCoordinate'), icon: 'location', run: () => copyText(coordinate) },
    commandEntry('plot.select', { divided: true }),
    commandEntry('plot.grid'),
    commandEntry('map.identify'),
    store.selectedIds.length > 0 && commandEntry('map.clear'),
    store.dirty && commandEntry('plot.save', { divided: true }),
  ])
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
  sketching = false
  measurementSketch = undefined
  measureSource.clear()
  measurement.value = ''
  identifyResult.value = null
  previewSource.clear()
}
let sketching = false
let measurementSketch: Feature<Geometry> | undefined
function finishMeasurement() {
  const draw = active.find((interaction) => interaction instanceof Draw)
  const geometry = measurementSketch?.getGeometry()
  if (!draw || !geometry) return
  // OL's live sketch includes the moving cursor and, for polygons, the closing point.
  const enough =
    geometry instanceof LineString
      ? geometry.getCoordinates().length >= 3
      : geometry instanceof Polygon && geometry.getCoordinates()[0].length >= 5
  if (enough) draw.finishDrawing()
  else draw.abortDrawing()
}
function activate(interaction: Interaction) {
  if (interaction instanceof Draw) {
    interaction.on('drawstart', () => {
      sketching = true
    })
    interaction.on(['drawend', 'drawabort'], () => {
      sketching = false
    })
  }
  map.addInteraction(interaction)
  active.push(interaction)
  // OL dispatches in reverse order; navigation must get the first chance.
  map.removeInteraction(rotationInteraction)
  map.addInteraction(rotationInteraction)
}
function keydown(event: KeyboardEvent) {
  if (
    (!classic.value && event.key !== 'Escape') ||
    !host.value?.clientWidth ||
    !host.value.clientHeight ||
    blockedKeys(event)
  )
    return
  if (event.key.toLowerCase() === 'v' && !event.shiftKey) {
    event.preventDefault()
    rotationHeld.value = true
    return
  }
  if (rotationHeld.value && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
    event.preventDefault()
    map.getView().adjustRotation(((event.key === 'ArrowLeft' ? -1 : 1) * Math.PI) / 36)
    return
  }
  if (event.key === 'Enter' && ['distance', 'area'].includes(store.tool)) {
    event.preventDefault()
    finishMeasurement()
    return
  }
  if (event.key !== 'Escape') return
  if (swipeActive.value) {
    swipe.value = false
    return
  }
  releaseRotation()
  const drawing = sketching
  active.forEach((interaction) => {
    if (interaction instanceof Draw) interaction.abortDrawing()
  })
  sketching = false
  previewSource.clear()
  if (drawing) {
    if (store.grid.active) store.grid.clicks = 0
    return
  }
  if (store.grid.active || store.tool !== 'select') {
    store.stopTools()
    gridSource.clear()
    action('select')
  } else if (
    store.selectedIds.length &&
    !document.querySelector('.el-overlay:not([style*="display: none"])')
  )
    store.selectedIds = []
}
/** Ground metres per EPSG:3857 unit around a segment (Web Mercator scale factor). */
function metresPerUnit(a: number[], b: number[]) {
  const planar = Math.hypot(b[0] - a[0], b[1] - a[1])
  return planar > 0 ? getLength(new LineString([a, b])) / planar : 1
}
function renderGrid() {
  gridSource.clear()
  store.grid.count = 0
  store.grid.plotLength = 0
  store.grid.plotWidth = 0
  store.grid.error = ''
  const corners = store.grid.corners
  if (!corners) return
  const frame = gridFrame(corners, store.grid.settings.shape)
  if (!frame) {
    store.grid.error = 'gridInvalidParameters'
    return
  }
  const result = gridCells(frame, store.grid.settings, metresPerUnit(corners[0], corners[1]))
  const outline = new Feature(
    new Polygon([result.boundary.length ? result.boundary : gridFrameRing(frame)]),
  )
  outline.set('frame', true)
  gridSource.addFeature(outline)
  store.grid.error = result.error
  store.grid.count = result.cells.length
  store.grid.plotLength = result.plotLength
  store.grid.plotWidth = result.plotWidth
  gridSource.addFeatures(result.cells.map((cell) => new Feature(new Polygon([cell.ring]))))
}
async function generateGrid() {
  const corners = store.grid.corners
  const frame = corners && gridFrame(corners, store.grid.settings.shape)
  if (!corners || !frame) return
  const { cells } = gridCells(frame, store.grid.settings, metresPerUnit(corners[0], corners[1]))
  if (!cells.length) return
  if (!store.collection.features.length && store.activeDataset?.data.crs)
    store.collection = { ...store.collection, crs: store.activeDataset.data.crs }
  const crs = store.collection.crs
  await ensureProjection(crs)
  const features = cells.map((cell) => {
    const feature = new Feature(new Polygon([cell.ring]))
    feature.setProperties({
      source: 'template',
      name: `${cell.row}-${cell.col}`,
      row: cell.row,
      col: cell.col,
      variety: '',
      field_id: store.fieldId,
      _key: crypto.randomUUID(),
    })
    return feature
  })
  const added = geojson.writeFeaturesObject(features, {
    dataProjection: crs,
    featureProjection: 'EPSG:3857',
  }) as unknown as Collection
  store.edited({ ...store.collection, features: [...store.collection.features, ...added.features] })
  ElMessage.success(format('plotsAdded', cells.length))
  store.stopTools()
  gridSource.clear()
  action('select')
}
function reviewPending() {
  store.inspectorFocus = 'auto'
  action('pendingExtent')
}
function action(name: string, params?: unknown) {
  if (name === 'controlPoint') {
    clearTool()
    previewSource.clear()
    const coordinate = params as number[]
    previewSource.addFeature(new Feature(new Point(coordinate)))
    map.getView().setCenter(coordinate)
    store.tool = 'select'
    return
  }
  // OL learns its size from a ResizeObserver that may not have fired yet for a dock panel that
  // was just shown; fitting then assumes a 100 px viewport. Read the real size first.
  map.updateSize()
  const view = map.getView()
  if (name === 'restoreView') {
    if (store.mapView.center && store.mapView.resolution) {
      view.setCenter(store.mapView.center)
      view.setResolution(store.mapView.resolution)
      view.setRotation(store.mapView.rotation || 0)
      needsInitialFit = false
    }
    return
  }
  if (name === 'north') {
    view.animate({ rotation: 0, duration: 180 })
    return
  }
  if (name === 'swipe') {
    if (rasters.value.length < 2) return
    swipe.value = !swipe.value
    return
  }
  if (name === 'zoomIn' || name === 'zoomOut') {
    view.animate({ zoom: (view.getZoom() || 2) + (name === 'zoomIn' ? 1 : -1), duration: 180 })
    return
  }
  if (name === 'pendingExtent') {
    const pending = store.pending
    if (!pending?.features.length) return
    void store.perform(async () => {
      await ensureProjection(pending.crs)
      if (store.pending !== pending || !map.getTarget()) return
      const features = geojson.readFeatures(withoutNullIds(pending), {
        dataProjection: pending.crs,
        featureProjection: 'EPSG:3857',
      })
      const extent = new VectorSource({ features }).getExtent()
      if (extent && Number.isFinite(extent[0]))
        view.fit(extent, { padding: [60, 60, 60, 60], maxZoom: 23, duration: 200 })
    })
    return
  }
  if (name === 'extent') {
    const dataset = store.activeDataset?.data.bbox?.length
      ? store.activeDataset
      : store.datasets.find((item) => item.data.kind === 'raster' && item.data.bbox?.length)
    if (dataset?.data.bbox?.length)
      view.fit(transformExtent(dataset.data.bbox, 'EPSG:4326', 'EPSG:3857'), {
        padding: [48, 48, 48, 48],
        maxZoom: 23,
        duration: 200,
      })
    else if (source.getFeatures().length)
      view.fit(source.getExtent()!, { padding: [48, 48, 48, 48], maxZoom: 23, duration: 200 })
    return
  }
  if (name === 'actualSize') {
    const resolution = store.activeDataset?.data.meta?.resolution?.[0]
    if (resolution) {
      const center = view.getCenter()
      const metres =
        store.activeDataset?.data.crs === 'EPSG:4326'
          ? Number(resolution) * 111320
          : Number(resolution)
      const scale = center ? metresPerUnit(center, [center[0] + 1, center[1]]) : 1
      view.animate({ resolution: metres / scale, duration: 180 })
    }
    return
  }
  if (name === 'goto') {
    view.animate({
      center: fromLonLat(params as number[]),
      zoom: Math.max(17, view.getZoom() || 2),
    })
    return
  }
  if (name === 'preset') {
    const record = store.activeDataset
    if (!record) return
    const presets = bandPresets(record)
    const bands = params === 'false' ? presets.falseColor : presets.trueColor
    if (bands)
      void store.perform(() => store.updateDataset(record, { style: { bands, colormap: '' } }))
    return
  }
  if (name === 'previous' || name === 'next') {
    const next = viewIndex + (name === 'previous' ? -1 : 1)
    if (next >= 0 && next < viewHistory.length) {
      viewIndex = next
      historyNavigation = true
      view.setCenter(viewHistory[next].center)
      view.setResolution(viewHistory[next].resolution)
      view.setRotation(viewHistory[next].rotation)
    }
    return
  }
  if (name === 'remove') {
    void store.perform(() => removePlots(store.selectedIds))
    return
  }
  if (name === 'fitPlots') {
    const extent =
      params === 'selection'
        ? select.getFeatures().getLength()
          ? new VectorSource({ features: select.getFeatures().getArray().slice() }).getExtent()
          : undefined
        : source.getFeatures().length
          ? source.getExtent()
          : undefined
    if (extent && Number.isFinite(extent[0]))
      view.fit(extent, { padding: [60, 60, 60, 60], maxZoom: 23, duration: 200 })
    return
  }
  if (name === 'gridGenerate') {
    void store.perform(generateGrid)
    return
  }
  clearTool()
  if (name !== 'grid') gridSource.clear()
  store.tool = name
  select.setActive(['select', 'modify', 'translate'].includes(name))
  if (name === 'toolBbox') {
    const draw = new Draw({ type: 'Circle', geometryFunction: createBox(), style: sketchStyle })
    draw.on('drawend', ({ feature }) => {
      const extent = feature.getGeometry()!.getExtent()
      store.mapPick?.accept([...extent])
    })
    activate(draw)
    return
  }
  if (name === 'grid') {
    store.grid.corners = null
    store.grid.clicks = 0
    store.grid.count = 0
    store.grid.error = ''
    gridSource.clear()
    const draw = new Draw({
      source: previewSource,
      type: 'LineString',
      maxPoints: 3,
      minPoints: 3,
      style: sketchStyle,
    })
    draw.on('drawstart', ({ feature }) => {
      feature.getGeometry()!.on('change', (event) => {
        const points = (event.target as LineString).getCoordinates()
        store.grid.clicks = Math.max(0, points.length - 1)
        gridSource.clear()
        if (points.length >= 3) {
          const frame = gridFrame(points, store.grid.settings.shape)
          if (frame) {
            const outline = new Feature(new Polygon([gridFrameRing(frame)]))
            outline.set('frame', true)
            gridSource.addFeature(outline)
          }
        }
      })
    })
    draw.on('drawend', ({ feature }) => {
      const points = (feature.getGeometry() as LineString).getCoordinates()
      setTimeout(() => previewSource.clear(), 0)
      if (!gridFrame(points, store.grid.settings.shape)) {
        store.grid.clicks = 0
        store.grid.error = 'gridInvalidParameters'
        return
      }
      store.grid.corners = points.slice(0, 3).map((point) => point.slice(0, 2))
      store.grid.clicks = 3
      map.removeInteraction(draw)
      active = active.filter((item) => item !== draw)
      renderGrid()
      const translate = new Translate({
        layers: [gridLayer],
        filter: (item) => !!item.get('frame'),
      })
      translate.on('translateend', ({ coordinate, startCoordinate }) => {
        if (!store.grid.corners) return
        const dx = coordinate[0] - startCoordinate[0],
          dy = coordinate[1] - startCoordinate[1]
        store.grid.corners = store.grid.corners.map((point) => [point[0] + dx, point[1] + dy])
        renderGrid()
      })
      activate(translate)
    })
    activate(draw)
    return
  }
  if (['draw', 'rectangle', 'rotatedRectangle'].includes(name)) {
    const draw = new Draw({
      source,
      type:
        name === 'rectangle' ? 'Circle' : name === 'rotatedRectangle' ? 'LineString' : 'Polygon',
      maxPoints: name === 'rotatedRectangle' ? 3 : undefined,
      minPoints: name === 'rotatedRectangle' ? 3 : undefined,
      geometryFunction: name === 'rectangle' ? createBox() : undefined,
      style: sketchStyle,
    })
    if (name === 'rotatedRectangle') {
      draw.on('drawstart', ({ feature }) => {
        feature.getGeometry()!.on('change', (event) => {
          const points = (event.target as LineString).getCoordinates()
          rotatedClicks.value = Math.max(0, points.length - 1)
          previewSource.clear()
          const ring = rotatedRectangleRing(points)
          if (ring) previewSource.addFeature(new Feature(new Polygon([ring])))
        })
      })
      draw.on('drawabort', () => {
        previewSource.clear()
        rotatedClicks.value = 0
      })
    }
    draw.on('drawend', ({ feature }) => {
      if (name === 'rotatedRectangle') {
        rotatedClicks.value = 0
        const ring = rotatedRectangleRing((feature.getGeometry() as LineString).getCoordinates())
        previewSource.clear()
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
      condition: (event) => noModifierKeys(event) && primaryAction(event),
      freehandCondition: () => false,
      stopClick: true,
    })
    draw.on('drawstart', ({ feature }) => {
      measurementSketch = feature
      measureSource.clear()
      measurement.value = ''
    })
    draw.on(['drawend', 'drawabort'], () => {
      measurementSketch = undefined
    })
    draw.on('drawend', ({ feature }) => {
      const geometry = feature.getGeometry()!
      measurement.value =
        name === 'area'
          ? `${getArea(geometry).toFixed(2)} m²`
          : `${getLength(geometry).toFixed(2)} m`
    })
    activate(draw)
  }
  if (
    store.snapping &&
    ['draw', 'rectangle', 'rotatedRectangle', 'modify', 'translate'].includes(name)
  )
    activate(new Snap({ source }))
}
/** Zoom below which the raster would be under ~96 px wide; skip those costly overview reads. */
function minimumZoom(bbox: number[] | undefined) {
  if (!bbox || bbox.length < 4) return undefined
  const latitude = Math.cos((((bbox[1] + bbox[3]) / 2) * Math.PI) / 180)
  const size = Math.max((bbox[2] - bbox[0]) * 111320 * latitude, (bbox[3] - bbox[1]) * 111320)
  if (!(size > 0)) return undefined
  return Math.max(0, Math.floor(Math.log2((156543.03 * latitude * 96) / size)))
}
function loadRasters() {
  const previous = rasterLayers.slice()
  previous.forEach((layer) => map.removeLayer(layer))
  rasterLayers = []
  const records = store.datasets.filter((item) => item.data.kind === 'raster')
  for (const record of records) {
    const style: Partial<components['schemas']['LayerStyle']> = record.data.style || {},
      bands = (style.bands || [1]).join(',')
    const background = record.data.meta?.data_role === 'semantic_class_mask'
      ? `&semantic_background_visible=${style.semantic_background_visible === true}`
      : ''
    const url = `${backendUrl(`/api/v1/tiles/${record.id}/{z}/{x}/{y}.png`)}?bands=${bands}&stretch=${style.stretch || 'percentile'}${style.colormap && (style.bands || [1]).length === 1 ? `&colormap=${style.colormap}` : ''}${background}`
    const existing = previous.find(
      (layer) => layer.get('datasetId') === record.id && layer.get('rasterUrl') === url,
    )
    if (existing) {
      existing.setVisible(style.visible !== false)
      existing.setOpacity(style.opacity ?? 1)
      map.addLayer(existing)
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
      minZoom: minimumZoom(record.data.bbox),
      visible: style.visible !== false,
      opacity: style.opacity ?? 1,
    })
    layer.set('datasetId', record.id)
    layer.set('rasterUrl', url)
    let clipped = false
    layer.on('prerender', (event) => {
      clipped =
        swipeActive.value &&
        record.id === swipeFront.value &&
        clipSwipe(event, swipeAxis.value, swipePosition.value / 100)
    })
    layer.on('postrender', (event) => {
      if (clipped && event.context && 'restore' in event.context) event.context.restore()
      clipped = false
    })
    map.addLayer(layer)
    rasterLayers.push(layer)
  }
  previous
    .filter((layer) => !rasterLayers.includes(layer))
    .forEach((layer) => {
      layer.getSource()?.clear()
      layer.getSource()?.dispose()
      layer.dispose()
    })
  syncLayerOrder()
  fitInitialView()
}
watch(
  () => store.observationId,
  () => {
    if (!map) return
    clearTimeout(viewSaveTimer)
    swipe.value = false
    releaseRotation()
    map.getView().setRotation(store.mapView.rotation || 0)
    needsInitialFit = !(store.mapView.center && store.mapView.resolution)
    viewHistory = []
    viewIndex = -1
    gridSource.clear()
    action('select')
  },
)
watch(
  () => store.collection,
  () => {
    if (map) plotsLoaded = store.perform(loadPlots)
  },
)
watch(() => store.selectedIds, syncSelection, { deep: true })
watch(
  () => [phenotype.thematic, store.observationId],
  () => {
    refreshClasses()
    source.changed()
  },
  { deep: true },
)
watch(
  () => store.vectorStyle,
  () => {
    refreshClasses()
    plotLayer.changed()
    void store.perform(store.persistView)
  },
  { deep: true },
)
watch(
  () => store.snapping,
  () => {
    if (!store.grid.active) action(store.tool)
  },
)
watch(
  () => ({ ...store.grid.settings }),
  () => renderGrid(),
)
watch(
  () => store.grid.active,
  (activeGrid) => {
    if (!activeGrid) gridSource.clear()
  },
)
watch(
  () => [store.overlays.plots, store.overlays.pending] as const,
  ([plots, pending]) => {
    plotLayer.setVisible(plots)
    pendingLayer.setVisible(pending)
  },
)
watch(
  () => store.pendingThreshold,
  () => pendingLayer.changed(),
)
watch(
  () => store.pending,
  async (pending) => {
    pendingSource.clear()
    if (!pending) return
    await ensureProjection(pending.crs)
    if (store.pending !== pending || !map.getTarget()) return
    pendingSource.addFeatures(
      geojson.readFeatures(withoutNullIds(pending), {
        dataProjection: pending.crs,
        featureProjection: 'EPSG:3857',
      }),
    )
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
  (id, previous) => {
    if (!map) return
    if (
      !store.collection.features.length &&
      store.activeDataset?.data.kind === 'raster' &&
      store.activeDataset.data.crs
    )
      store.collection = { ...store.collection, crs: store.activeDataset.data.crs }
    if (id && !previous && !Object.keys(store.mapView).length) action('extent')
    void store.perform(store.persistView)
  },
)
onMounted(() => {
  needsInitialFit = !(store.mapView.center && store.mapView.resolution)
  map = new Map({
    target: host.value,
    // OL defaults to `onFocusOnly: true`; with the focusable canvas, wheel zoom and the first
    // drag after switching views waited for a click. Navigate whenever the pointer is here.
    interactions: defaultInteractions({ onFocusOnly: false }),
    controls: [new ScaleLine({ target: scaleHost.value, units: 'metric', minWidth: 72 })],
    layers: [...basemaps.layers, plotLayer, pendingLayer, gridLayer, measureLayer, previewLayer],
    view: new View({ center: fromLonLat([118.8, 32.0]), zoom: 5, maxZoom: 27 }),
  })
  plotLayer.setVisible(store.overlays.plots)
  pendingLayer.setVisible(store.overlays.pending)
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
    map.getView().setRotation(store.mapView.rotation || 0)
  }
  rotation.value = map.getView().getRotation()
  map.getView().on('change:rotation', () => {
    rotation.value = map.getView().getRotation()
  })
  select = new Select({ layers: [plotLayer], style: null, hitTolerance: 4 })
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
    if (store.tool === 'toolPoint') {
      store.mapPick?.accept([...event.coordinate])
      return
    }
    if (store.tool === 'identify' && store.datasetId)
      void store.perform(async () => {
        const [lon, lat] = toLonLat(event.coordinate)
        const result = unwrap(
          await api().GET('/api/v1/datasets/{identifier}/identify', {
            params: { path: { identifier: store.datasetId }, query: { lon, lat } },
          }),
        )
        identifyResult.value = {
          x: event.pixel[0],
          y: event.pixel[1],
          values: result.values.map((value) => (value == null ? '—' : Number(value).toFixed(3))),
        }
      })
  })
  map.on('moveend', () => {
    const view = map.getView(),
      resolution = view.getResolution() || 1
    const center = view.getCenter()
    const ground = center
      ? resolution * metresPerUnit(center, [center[0] + 1, center[1]])
      : resolution
    store.scale = `1:${Math.round(ground * 3779.5276).toLocaleString()}`
    if (!historyNavigation) {
      viewHistory = viewHistory.slice(0, viewIndex + 1)
      viewHistory.push({
        center: view.getCenter()!.slice(),
        resolution,
        rotation: view.getRotation(),
      })
      if (viewHistory.length > 100) viewHistory.shift()
      viewIndex = viewHistory.length - 1
    }
    historyNavigation = false
    clearTimeout(viewSaveTimer)
    const observationId = store.observationId
    if (!observationId || needsInitialFit) return
    viewSaveTimer = setTimeout(() => {
      if (store.observationId !== observationId || needsInitialFit) return
      store.mapView = { center: view.getCenter(), resolution, rotation: view.getRotation() }
      void store.perform(store.persistView)
    }, 650)
  })
  store.mapAction = action
  action('restoreView')
  loadRasters()
  plotsLoaded = store.perform(loadPlots)
  void store.perform(async () => {
    if (store.pending) {
      await ensureProjection(store.pending.crs)
      pendingSource.addFeatures(
        geojson.readFeatures(withoutNullIds(store.pending), {
          dataProjection: store.pending.crs,
          featureProjection: 'EPSG:3857',
        }),
      )
    }
  })
  action(store.grid.active ? 'grid' : store.tool === 'grid' ? 'select' : store.tool)
  map.removeInteraction(rotationInteraction)
  map.addInteraction(rotationInteraction)
  if (!Object.keys(store.mapView).length && store.datasets.length) action('extent')
  observer = new ResizeObserver(() => {
    map.updateSize()
    fitInitialView()
  })
  observer.observe(host.value!)
  window.addEventListener('keydown', keydown)
  window.addEventListener('keyup', keyup)
  window.addEventListener('blur', releaseRotation)
  host.value!.addEventListener('contextmenu', contextmenu)
})
onUnmounted(() => {
  finishStartupFrame?.()
  clearTimeout(viewSaveTimer)
  releaseRotation()
  observer.disconnect()
  host.value?.removeEventListener('contextmenu', contextmenu)
  map.setTarget(undefined)
  basemaps.dispose()
  store.mapAction = () => {}
  window.removeEventListener('keydown', keydown)
  window.removeEventListener('keyup', keyup)
  window.removeEventListener('blur', releaseRotation)
})
const stageHint = computed(() => {
  if (store.tool === 'grid' && store.grid.active && !store.grid.corners)
    return [
      t('gridStart'),
      t('gridDirection'),
      t(store.grid.settings.shape === 'parallelogram' ? 'gridOppositeCorner' : 'gridWidth'),
    ][Math.min(2, store.grid.clicks)]
  if (store.tool === 'rotatedRectangle')
    return [t('gridStart'), t('direction'), t('width')][Math.min(2, rotatedClicks.value)]
  return ''
})
</script>
<template>
  <div
    class="map-document"
    :class="{
      dragging,
      [`tool-${store.tool}`]: true,
      rotating: rotationHeld || store.tool === 'rotate',
    }"
    @dragover.prevent="dragging = !!store.observationId"
    @dragleave.self="dragging = false"
    @drop.prevent="store.perform(() => drop($event))"
  >
    <div
      ref="host"
      class="map-canvas"
      tabindex="0"
      :aria-label="t('map')"
      :aria-busy="mapLoading"
      @pointerdown.capture="host?.focus({ preventScroll: true })"
    />
    <div
      v-if="mapLoading && rasters.some((record) => record.data.style?.visible !== false)"
      class="imagery-loading"
    >
      <span class="spinner small" aria-hidden="true" />{{ t('mapLoadingImagery') }}
    </div>
    <template v-if="swipeActive">
      <div class="map-swipe-toolbar">
        <YSelect
          :model-value="swipeFront"
          :aria-label="t('swipeFront')"
          :options="
            rasters.map((item) => ({ value: item.id, label: String(item.data.name || item.id) }))
          "
          @update:model-value="selectSwipe('front', String($event))"
        />
        <button
          :title="t('swipeSwap')"
          :aria-label="t('swipeSwap')"
          @click="[swipeFront, swipeBack] = [swipeBack, swipeFront]"
        >
          <Icon name="arrow_swap" :size="16" />
        </button>
        <YSelect
          :model-value="swipeBack"
          :aria-label="t('swipeBack')"
          :options="
            rasters.map((item) => ({ value: item.id, label: String(item.data.name || item.id) }))
          "
          @update:model-value="selectSwipe('back', String($event))"
        />
        <YSelect
          v-model="swipeAxis"
          :aria-label="t('swipeDirection')"
          :options="[
            { value: 'vertical', label: t('swipeVertical') },
            { value: 'horizontal', label: t('swipeHorizontal') },
          ]"
        />
        <button :title="t('close')" :aria-label="t('close')" @click="swipe = false">
          <Icon name="dismiss" :size="16" />
        </button>
      </div>
      <div
        class="map-swipe-divider"
        :class="swipeAxis"
        :style="
          swipeAxis === 'vertical' ? { left: `${swipePosition}%` } : { top: `${swipePosition}%` }
        "
        role="slider"
        tabindex="0"
        :aria-label="t('swipePosition')"
        :aria-orientation="swipeAxis === 'vertical' ? 'horizontal' : 'vertical'"
        :aria-valuemin="0"
        :aria-valuemax="100"
        :aria-valuenow="Math.round(swipePosition)"
        @pointerdown.stop.prevent="swipeDown"
        @pointermove.stop="swipeMove"
        @pointerup="($event.currentTarget as HTMLElement).releasePointerCapture($event.pointerId)"
        @keydown="swipeKey"
      >
        <span><Icon name="arrow_swap" :size="18" /></span>
      </div>
    </template>
    <div v-if="!store.observationId && basemap === 'none'" class="map-empty">
      <Icon name="camera" :size="40" />
      <strong>{{ t('emptyObservations') }}</strong>
      <button
        v-if="store.experimentId"
        class="button primary"
        @click="commands.execute('observation.new')"
      >
        <Icon name="camera_add" :size="16" />{{ t('newObservation') }}
      </button>
    </div>
    <div
      v-else-if="basemap === 'none' && store.observationId && !store.datasets.length && !store.collection.features.length && !importing.length"
      class="map-empty"
    >
      <Icon name="image_add" :size="40" />
      <strong>{{ t('emptyRaster') }}</strong>
      <button class="button primary" @click="commands.execute('data.raster')">
        <Icon name="image_add" :size="16" />{{ t('importRaster') }}
      </button>
    </div>
    <div class="map-top">
      <div v-if="basemapFailed" class="map-pill warning" role="status">
        {{ t('basemapLoadFailed') }}
        <button class="pill-button" @click="retryBasemap">{{ t('basemapRetry') }}</button>
      </div>
      <div v-for="job in importing" :key="job.id" class="map-pill">
        <span class="spinner small" />{{ job.message }}
        <span class="progress-bar inline"
          ><i :style="{ width: `${Math.round(job.progress * 100)}%` }"
        /></span>
        <span class="mono">{{ Math.round(job.progress * 100) }}%</span>
      </div>
      <div v-if="stageHint" class="map-pill accent">
        <Icon :name="store.tool === 'grid' ? 'grid_dots' : 'shapes'" :size="14" />{{ stageHint
        }}<kbd>Esc</kbd>
      </div>
      <div v-if="measurement" class="map-pill">
        <Icon name="ruler" :size="14" /><span class="mono">{{ measurement }}</span>
      </div>
      <div v-if="store.pending" class="map-pill warning">
        <Icon name="sparkle" :size="14" />{{ t('candidates') }}
        <b class="mono">{{ store.pending.features.length }}</b>
        <button class="pill-button" @click="reviewPending">
          {{ t('preview') }}
        </button>
      </div>
    </div>
    <div
      v-if="identifyResult"
      class="identify-card"
      :style="{ left: `${identifyResult.x + 12}px`, top: `${identifyResult.y + 12}px` }"
    >
      <div v-for="(value, index) in identifyResult.values" :key="index">
        <span>B{{ index + 1 }}</span
        ><b class="mono">{{ value }}</b>
      </div>
    </div>
    <div v-if="store.dirty" class="map-top-right">
      <div class="map-save" role="status">
        <span class="dirty-dot" />{{ t('unsaved') }}
        <button class="button primary small" @click="commands.execute('plot.save')">
          <Icon name="save" :size="14" />{{ t('save') }}<kbd>{{ formatShortcut('Ctrl+S') }}</kbd>
        </button>
      </div>
    </div>
    <div v-if="basemap !== 'none'" class="map-basemap-credit">{{ t('basemapCredit') }}</div>
    <div class="map-controls">
      <DropdownMenuRoot v-model:open="basemapMenuOpen" :modal="false">
        <DropdownMenuTrigger
          class="map-basemap-trigger"
          :title="t('basemap')"
          :aria-label="t('basemap')"
        >
          <Icon name="map" :size="16" />
        </DropdownMenuTrigger>
        <DropdownMenuPortal>
          <DropdownMenuContent
            class="y-popover map-basemap-menu"
            side="left"
            align="end"
            :side-offset="8"
            :collision-padding="12"
            data-own-keys
            :aria-label="t('basemap')"
          >
            <DropdownMenuRadioGroup
              :model-value="basemap"
              @update:model-value="selectBasemap"
            >
              <DropdownMenuRadioItem
                v-for="option in basemapOptions"
                :key="option.value"
                :value="option.value"
                class="y-menu-item"
              >
                {{ option.label }}
                <DropdownMenuItemIndicator class="y-menu-check">
                  <Icon name="checkmark" :size="14" />
                </DropdownMenuItemIndicator>
              </DropdownMenuRadioItem>
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenuPortal>
      </DropdownMenuRoot>
      <button
        v-if="classic"
        :title="t('swipeCompare')"
        :aria-label="t('swipeCompare')"
        :aria-pressed="swipe"
        :disabled="rasters.length < 2"
        @click="action('swipe')"
      >
        <Icon name="arrow_swap" :size="16" />
      </button>
      <button
        v-if="classic"
        :title="`${t('rotateMap')} (V)`"
        :aria-label="t('rotateMap')"
        :aria-pressed="store.tool === 'rotate'"
        @click="commands.execute('map.rotate')"
      >
        <Icon name="arrow_clockwise" :size="16" />
      </button>
      <button :title="t('zoomIn')" :aria-label="t('zoomIn')" @click="action('zoomIn')">
        <Icon name="zoom_in" :size="16" />
      </button>
      <button :title="t('zoomOut')" :aria-label="t('zoomOut')" @click="action('zoomOut')">
        <Icon name="zoom_out" :size="16" />
      </button>
      <button :title="t('extent')" :aria-label="t('extent')" @click="action('extent')">
        <Icon name="zoom_fit" :size="16" />
      </button>
      <button v-if="attributesToggle" ref="attributesToggleButton" type="button"
        :title="t(attributesVisible ? 'collapseAttributes' : 'attributes')"
        :aria-label="t(attributesVisible ? 'collapseAttributes' : 'attributes')"
        :aria-pressed="attributesVisible" :disabled="!store.observationId"
        @click="emit('toggleAttributes')">
        <Icon name="table" :size="16" />
      </button>
    </div>
    <div class="map-bottom-left">
      <button
        v-if="classic"
        class="map-compass"
        :title="t('northUp')"
        :aria-label="t('northUp')"
        @click="action('north')"
      >
        <svg viewBox="0 0 64 64" aria-hidden="true">
          <circle cx="32" cy="32" r="29" />
          <g :transform="`rotate(${(rotation * 180) / Math.PI} 32 32)`">
            <text x="32" y="15" text-anchor="middle">{{ t('northSymbol') }}</text>
            <path class="north-arrow" d="M32 19 43 48 32 41Z" />
            <path class="south-arrow" d="M32 19 21 48 32 41Z" />
          </g>
        </svg>
        <span class="mono">{{ heading.toFixed(1) }}°</span>
      </button>
      <div v-if="legendEntries.length" class="map-legend">
        <strong v-if="thematicTitle">{{ thematicTitle }}</strong>
        <div v-for="entry in legendEntries" :key="entry.label">
          <i :style="{ background: entry.color }" /><span>{{ entry.label }}</span>
        </div>
      </div>
      <div ref="scaleHost" class="map-scale" />
    </div>
    <div v-if="dragging" class="drop-zone"><Icon name="arrow_upload" :size="40" /></div>
  </div>
</template>
<style scoped>
.map-basemap-menu {
  min-width: 176px;
  max-height: var(--reka-dropdown-menu-content-available-height);
  transform-origin: var(--reka-dropdown-menu-content-transform-origin);
}
.imagery-loading {
  position: absolute;
  z-index: 1;
  top: 12px;
  left: 12px;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 9px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow-sm);
  color: var(--yz-muted);
  font-size: var(--yz-fs-sm);
  pointer-events: none;
  animation: reveal-loading 140ms ease 180ms both;
}
@keyframes reveal-loading {
  from { opacity: 0; }
  to { opacity: 1; }
}
:root[data-motion='reduced'] .imagery-loading,
:root[data-motion='reduced'] .imagery-loading .spinner {
  animation: none;
}
</style>
