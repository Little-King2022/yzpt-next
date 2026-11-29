<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Collection from 'ol/Collection'
import Feature from 'ol/Feature'
import OlMap from 'ol/Map'
import View from 'ol/View'
import type { Coordinate } from 'ol/coordinate'
import Point from 'ol/geom/Point'
import Polygon from 'ol/geom/Polygon'
import Draw, { createBox } from 'ol/interaction/Draw'
import Modify from 'ol/interaction/Modify'
import ImageLayer from 'ol/layer/Image'
import VectorLayer from 'ol/layer/Vector'
import Projection from 'ol/proj/Projection'
import ImageStatic from 'ol/source/ImageStatic'
import VectorSource from 'ol/source/Vector'
import CircleStyle from 'ol/style/Circle'
import Fill from 'ol/style/Fill'
import Stroke from 'ol/style/Stroke'
import Style from 'ol/style/Style'
import { authorizedFetch } from '../../api/client'
import Icon from '../../app/Icon.vue'
import type { AnnotationImage, AnnotationIssue, AnnotationObject, GeometryEdit } from './api'
import { boundedSketchStyle, clampMapPoint, classColor, mapRing, pixelGeometry } from './geometry'
import { mt } from '../zh-CN'

const props = withDefaults(
  defineProps<{
    image: AnnotationImage
    objects: AnnotationObject[]
    selected: string
    mode: 'select' | 'box' | 'polygon'
    editable: boolean
    invalidObjects: ReadonlyMap<string, string>
    issue?: AnnotationIssue
    showAnnotations?: boolean
    activeClassLabel?: string
  }>(),
  { showAnnotations: true, activeClassLabel: '' },
)
const emit = defineEmits<{
  select: [id: string]
  draw: [geometry: GeometryEdit]
  modify: [id: string, geometry: GeometryEdit]
}>()
const target = ref<HTMLDivElement>()
const failed = ref(false)
const { width, height } = props.image.image
const extent = [0, -height, width, 0]
const projection = new Projection({ code: 'annotation-pixels', units: 'pixels', extent })
const raster = new ImageLayer<ImageStatic>()
const maskLayer = new ImageLayer<ImageStatic>()
const shapes = new VectorSource<Feature<Polygon>>()
const vector = new VectorLayer({
  source: shapes,
  style(feature) {
    const object = feature.get('object') as AnnotationObject | undefined
    const isSelected = object?.id === props.selected
    const invalid = !!object && props.invalidObjects.has(object.id)
    const color = invalid ? '#f87171' : object ? classColor(object.class_id) : '#facc15'
    const outline = new Style({
      zIndex: invalid ? 3 : isSelected ? 2 : 1,
      stroke: new Stroke({
        color: isSelected && !invalid ? '#f8fafc' : color,
        width: isSelected || invalid ? 3 : 2,
        lineDash: invalid || object?.review === 'flagged' || !object ? [5, 4] : undefined,
      }),
      fill: new Fill({ color: color + (isSelected ? '55' : '22') }),
    })
    if (!invalid) return outline
    const point = (feature.getGeometry() as Polygon).getFirstCoordinate()
    return [
      outline,
      new Style({
        geometry: new Point(point),
        zIndex: 3,
        image: new CircleStyle({ radius: 4, fill: new Fill({ color }) }),
      }),
    ]
  },
})
let map: OlMap | undefined
let draw: Draw | undefined
let observer: ResizeObserver | undefined
const selectedFeatures = new Collection<Feature<Polygon>>()
const modify = new Modify({
  features: selectedFeatures,
  insertVertexCondition: () => Boolean(selectedFeatures.item(0)?.get('object').polygon),
})
modify.on('modifyend', (event) => {
  for (const feature of event.features.getArray() as Feature<Polygon>[]) {
    const object = feature.get('object') as AnnotationObject
    const geometry = feature.getGeometry()
    if (geometry) {
      emit(
        'modify',
        object.id,
        pixelGeometry(geometry.getCoordinates()[0]!, width, height, Boolean(object.polygon)),
      )
    }
  }
})
function renderObjects() {
  const features: Feature<Polygon>[] = []
  for (const object of props.objects) {
    if (object.review === 'rejected') continue
    const ring = mapRing(object)
    if (ring.length) features.push(new Feature({ geometry: new Polygon([ring]), object }))
  }
  if (props.issue?.code === 'model_false_positive') {
    const ring = mapRing({ bbox: props.issue.bbox })
    if (ring.length) features.push(new Feature(new Polygon([ring])))
  }
  shapes.clear()
  shapes.addFeatures(features)
  selectedFeatures.clear()
  const selected = features.find((feature) => feature.get('object')?.id === props.selected)
  if (selected) selectedFeatures.push(selected)
}
function syncMode() {
  if (!map) return
  if (draw) map.removeInteraction(draw)
  modify.setActive(props.editable && props.mode === 'select')
  if (!props.editable || props.mode === 'select') return
  const polygon = props.mode === 'polygon'
  const box = createBox()
  const clamp = (point: Coordinate) => clampMapPoint(point, width, height)
  draw = new Draw({
    type: polygon ? 'Polygon' : 'Circle',
    style: boundedSketchStyle(width, height),
    geometryFunction(coordinates, geometry, projection) {
      if (!polygon) return box((coordinates as Coordinate[]).map(clamp), geometry, projection)
      const ring = (coordinates as Coordinate[][])[0]!.map(clamp)
      if (ring.length) ring.push([...ring[0]!])
      const shape = (geometry as Polygon | undefined) ?? new Polygon([])
      shape.setCoordinates([ring])
      return shape
    },
  })
  draw.on('drawend', ({ feature }) => {
    const geometry = feature.getGeometry() as Polygon
    emit('draw', pixelGeometry(geometry.getCoordinates()[0]!, width, height, polygon))
  })
  map.addInteraction(draw)
}
function fit() {
  const size = map?.getSize()
  if (size?.[0] && size[1]) map?.getView().fit(extent, { padding: [8, 8, 8, 8] })
}
function focusObject(id: string) {
  if (!map) return
  const object = props.objects.find((row) => row.id === id)
  if (!object) return
  let bbox = object.bbox
  if ((!bbox || bbox.length !== 4) && object.polygon?.length) {
    const xs = object.polygon.map(([px]) => px)
    const ys = object.polygon.map(([, py]) => py)
    const minX = Math.min(...xs)
    const minY = Math.min(...ys)
    bbox = [minX, minY, Math.max(...xs) - minX, Math.max(...ys) - minY]
  }
  if (!bbox || bbox.length !== 4) return
  const [x, y, w, h] = bbox
  if (w > 0 && h > 0) {
    map.getView().fit([x, -y - h, x + w, -y], {
      padding: [64, 64, 64, 64],
      duration: 180,
      minResolution: 1,
    })
  }
}
defineExpose({ fit, focusObject })
function focusIssue() {
  const issue = props.issue
  const object = props.objects.find((row) => row.id === issue?.object_ids?.[0])
  const bbox = issue?.bbox ?? object?.bbox
  if (!bbox || !map) return
  const [x, y, w, h] = bbox
  if (w > 0 && h > 0)
    map.getView().fit([x, -y - h, x + w, -y], { padding: [60, 60, 60, 60], duration: 180 })
}
const request = new AbortController()
let imageUrl: string | undefined
let maskRequest: AbortController | undefined
let maskUrl: string | undefined
const selectedMask = () =>
  props.objects.find((object) => object.id === props.selected && object.review !== 'rejected')
async function displayMask() {
  maskRequest?.abort()
  maskLayer.setSource(null)
  if (maskUrl) URL.revokeObjectURL(maskUrl)
  maskUrl = undefined
  const object = selectedMask()
  if (!object?.mask_url || object.bbox?.length !== 4) return
  const controller = new AbortController()
  maskRequest = controller
  try {
    const response = await authorizedFetch(object.mask_url, { signal: controller.signal })
    if (!response.ok) return
    const blob = await response.blob()
    if (controller.signal.aborted) return
    maskUrl = URL.createObjectURL(blob)
    const [x, y, w, h] = object.bbox as [number, number, number, number]
    maskLayer.setSource(
      new ImageStatic({ url: maskUrl, projection, imageExtent: [x, -y - h, x + w, -y] }),
    )
  } catch {
    // The vector outline remains available if the mask preview cannot be loaded.
  }
}
onMounted(async () => {
  if (!target.value) return
  map = new OlMap({
    target: target.value,
    layers: [raster, maskLayer, vector],
    view: new View({
      projection,
      extent,
      center: [width / 2, -height / 2],
      resolution: 1,
      maxResolution: Math.max(width, height) / 32,
      minResolution: 0.06,
      showFullExtent: true,
    }),
  })
  map.addInteraction(modify)
  map.on('singleclick', (event) => {
    if (props.mode !== 'select') return
    const id = map?.forEachFeatureAtPixel(
      event.pixel,
      (feature) => feature.get('object')?.id as string | undefined,
      { hitTolerance: 6 },
    )
    emit('select', id ?? '')
  })
  let fitted = false
  observer = new ResizeObserver(() => {
    map?.updateSize()
    const size = map?.getSize()
    if (!fitted && size?.[0] && size[1]) {
      fitted = true
      fit()
      focusIssue()
    }
  })
  observer.observe(target.value)
  renderObjects()
  syncMode()
  try {
    const response = await authorizedFetch(props.image.image_url, { signal: request.signal })
    if (!response.ok) throw new Error(mt('annotationImageError'))
    const blob = await response.blob()
    if (request.signal.aborted) return
    imageUrl = URL.createObjectURL(blob)
    const source = new ImageStatic({ url: imageUrl, projection, imageExtent: extent })
    source.on('imageloaderror', () => (failed.value = true))
    raster.setSource(source)
  } catch {
    if (!request.signal.aborted) failed.value = true
  }
})
watch(() => [props.objects, props.selected, props.issue], renderObjects)
watch(
  () => props.invalidObjects,
  () => vector.changed(),
)
watch(() => [props.mode, props.editable], syncMode)
watch(
  () => props.showAnnotations,
  (visible) => {
    vector.setVisible(visible)
    maskLayer.setVisible(visible)
  },
  { immediate: true },
)
watch(() => props.issue, focusIssue)
watch(() => selectedMask()?.mask_url, displayMask, { immediate: true })
onBeforeUnmount(() => {
  request.abort()
  maskRequest?.abort()
  observer?.disconnect()
  map?.dispose()
  if (imageUrl) URL.revokeObjectURL(imageUrl)
  if (maskUrl) URL.revokeObjectURL(maskUrl)
})
</script>

<template>
  <div class="annotation-canvas">
    <div
      ref="target"
      class="pixel-map"
      :class="{ 'is-drawing': props.mode !== 'select' }"
      tabindex="0"
      role="region"
      :aria-label="mt('annotationCanvas')"
    />
    <div v-if="props.mode !== 'select'" class="mode-badge" aria-hidden="true">
      <Icon name="draw_shape" :size="13" />
      <span>{{ mt(props.mode) }}</span>
      <span v-if="props.activeClassLabel" class="mode-sep">·</span>
      <span v-if="props.activeClassLabel">{{ props.activeClassLabel }}</span>
    </div>
    <button type="button" class="button small fit" @click="fit">
      <Icon name="zoom_fit" :size="14" /><span>{{ mt('annotationFit') }}</span>
    </button>
    <p v-if="failed" class="image-error" role="alert">{{ mt('annotationImageError') }}</p>
  </div>
</template>

<style scoped>
.annotation-canvas {
  position: relative;
  isolation: isolate;
  min-width: 0;
  overflow: hidden;
  background: #17212d;
}
.pixel-map {
  width: 100%;
  height: clamp(330px, 47vh, 650px);
}
.pixel-map.is-drawing {
  cursor: crosshair;
}
.mode-badge {
  position: absolute;
  top: 10px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 11px;
  border: 1px solid rgb(255 255 255 / 20%);
  border-radius: 999px;
  background: rgb(23 32 42 / 84%);
  color: #f8fafc;
  font-size: var(--yz-fs-xs);
  font-weight: 500;
  pointer-events: none;
  backdrop-filter: blur(8px);
}
.mode-sep {
  opacity: 0.55;
}
.pixel-map :deep(.ol-zoom) {
  top: 10px;
  left: 10px;
  display: grid;
  gap: 1px;
  padding: 3px;
  border-radius: 9px;
  background: rgb(23 32 42 / 78%);
  backdrop-filter: blur(8px);
}
.pixel-map :deep(.ol-zoom button) {
  width: 28px;
  height: 28px;
  margin: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #f8fafc;
  font-size: 15px;
  font-weight: 500;
  cursor: pointer;
}
.pixel-map :deep(.ol-zoom button:hover) {
  background: rgb(255 255 255 / 16%);
}
.fit {
  position: absolute;
  inset: auto 10px 10px auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 12px;
  border: 1px solid rgb(255 255 255 / 20%);
  border-radius: 999px;
  background: rgb(23 32 42 / 80%);
  color: #f8fafc;
  font-size: var(--yz-fs-xs);
  backdrop-filter: blur(8px);
}
.fit:hover {
  background: rgb(23 32 42 / 92%);
  border-color: rgb(255 255 255 / 32%);
}
.image-error {
  position: absolute;
  inset: 10px 10px auto;
  color: #fff;
}
</style>
