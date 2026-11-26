<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Collection from 'ol/Collection'
import Feature from 'ol/Feature'
import Map from 'ol/Map'
import View from 'ol/View'
import Polygon from 'ol/geom/Polygon'
import Draw, { createBox } from 'ol/interaction/Draw'
import Modify from 'ol/interaction/Modify'
import ImageLayer from 'ol/layer/Image'
import VectorLayer from 'ol/layer/Vector'
import Projection from 'ol/proj/Projection'
import ImageStatic from 'ol/source/ImageStatic'
import VectorSource from 'ol/source/Vector'
import Fill from 'ol/style/Fill'
import Stroke from 'ol/style/Stroke'
import Style from 'ol/style/Style'
import { authorizedFetch } from '../../api/client'
import type { AnnotationImage, AnnotationIssue, AnnotationObject, GeometryEdit } from './api'
import { classColor, mapRing, pixelGeometry } from './geometry'
import { mt } from '../zh-CN'

const props = defineProps<{
  image: AnnotationImage
  objects: AnnotationObject[]
  selected: string
  mode: 'select' | 'box' | 'polygon'
  editable: boolean
  issue?: AnnotationIssue
}>()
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
    const color = object ? classColor(object.class_id) : '#facc15'
    return new Style({
      zIndex: isSelected ? 2 : 1,
      stroke: new Stroke({
        color: isSelected ? '#f8fafc' : color,
        width: isSelected ? 3 : 2,
        lineDash: object?.review === 'flagged' || !object ? [5, 4] : undefined,
      }),
      fill: new Fill({ color: color + (isSelected ? '55' : '22') }),
    })
  },
})
let map: Map | undefined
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
  draw = new Draw({
    type: polygon ? 'Polygon' : 'Circle',
    geometryFunction: polygon ? undefined : createBox(),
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
  map = new Map({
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
watch(() => [props.mode, props.editable], syncMode)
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
      tabindex="0"
      role="region"
      :aria-label="mt('annotationCanvas')"
    />
    <button type="button" class="button small fit" @click="fit">{{ mt('annotationFit') }}</button>
    <p v-if="failed" class="image-error" role="alert">{{ mt('annotationImageError') }}</p>
  </div>
</template>

<style scoped>
.annotation-canvas {
  position: relative;
  isolation: isolate;
  min-width: 0;
  border-radius: 9px;
  overflow: hidden;
  border: 1px solid var(--yz-border);
  background: #17212d;
}
.pixel-map {
  width: 100%;
  height: clamp(330px, 47vh, 650px);
}
.fit {
  position: absolute;
  inset: auto 8px 8px auto;
}
.image-error {
  position: absolute;
  inset: 10px 10px auto;
  color: #fff;
}
</style>
