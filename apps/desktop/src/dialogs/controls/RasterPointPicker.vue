<script setup lang="ts">
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import Feature from 'ol/Feature'
import Point from 'ol/geom/Point'
import Map from 'ol/Map'
import View from 'ol/View'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import VectorSource from 'ol/source/Vector'
import { Circle as CircleStyle, Fill, Stroke, Style, Text } from 'ol/style'
import ImageTileSource from 'ol/source/ImageTile'
import { containsCoordinate } from 'ol/extent'
import { transform, transformExtent } from 'ol/proj'
import { ensureProjection } from '../../app/pending'
import type { PointDraft } from '../../app/corrections'
import { authorizedFetch } from '../../api/client'
import { bandPresets } from '../../map/raster'
import { t } from '../../app/i18n'
import type { RecordView } from '../../stores/workbench'

const props = defineProps<{
  dataset: RecordView
  points: PointDraft[]
  side: 'src' | 'dst'
  selected: string
}>()
const emit = defineEmits<{ pick: [number[]] }>()
const container = ref<HTMLElement>()
const ready = ref(false)
const failed = ref(false)
let map: Map | undefined
const markers = new VectorSource()
watch(
  [() => props.points, () => props.side, () => props.selected, () => props.dataset.data.crs],
  async (_, __, cleanup) => {
    let active = true
    cleanup(() => {
      active = false
    })
    try {
      await ensureProjection(props.dataset.data.crs)
    } catch {
      return
    }
    if (!active) return
    markers.clear()
    for (const [index, p] of props.points.entries()) {
      const x = p[`${props.side}_x`],
        y = p[`${props.side}_y`]
      if (typeof x !== 'number' || typeof y !== 'number') continue
      const feature = new Feature(new Point(transform([x, y], props.dataset.data.crs, 'EPSG:3857')))
      feature.setStyle(
        new Style({
          image: new CircleStyle({
            radius: p.id === props.selected ? 6 : 4,
            fill: new Fill({ color: p.id === props.selected ? '#e87916' : '#1976b9' }),
            stroke: new Stroke({ color: '#fff', width: 2 }),
          }),
          text: new Text({
            text: String(index + 1),
            offsetY: -14,
            fill: new Fill({ color: '#152a3a' }),
            stroke: new Stroke({ color: '#fff', width: 3 }),
          }),
        }),
      )
      markers.addFeature(feature)
    }
  },
  { immediate: true, deep: true },
)
onMounted(() => {
  const { id, data } = props.dataset
  if (data.bbox?.length !== 4) return
  const extent = transformExtent(data.bbox, 'EPSG:4326', 'EPSG:3857', 16)
  const bands = bandPresets(props.dataset).trueColor.join(',')
  const source = new ImageTileSource({
    maxZoom: 26,
    wrapX: false,
    interpolate: false,
    loader: async (z, x, y, { signal }) => {
      const response = await authorizedFetch(
        `/api/v1/tiles/${id}/${z}/${x}/${y}.png?bands=${bands}&stretch=percentile`,
        { signal },
      )
      if (response.status === 204) return new OffscreenCanvas(256, 256)
      if (!response.ok) throw new Error(t('pointPreviewUnavailable'))
      return createImageBitmap(await response.blob())
    },
  })
  source.on('tileloaderror', () => {
    failed.value = true
  })
  const view = new View({ maxZoom: 26, extent, smoothExtentConstraint: false })
  map = new Map({
    target: container.value,
    layers: [new TileLayer({ source, extent }), new VectorLayer({ source: markers })],
    view,
  })
  map.updateSize()
  view.fit(extent, { padding: [5, 5, 5, 5] })
  map.on('singleclick', ({ coordinate }) => {
    if (containsCoordinate(extent, coordinate)) emit('pick', coordinate)
  })
  ready.value = true
})
onBeforeUnmount(() => {
  map?.setTarget(undefined)
  map?.dispose()
})
</script>
<template>
  <section class="point-picker">
    <strong>{{ dataset.name }}</strong>
    <div ref="container" class="pick-canvas" tabindex="0" :aria-label="t('pickRasterPoint')" />
    <small v-if="!ready || failed" role="status">{{ t('pointPreviewUnavailable') }}</small>
  </section>
</template>
<style scoped>
.point-picker {
  display: grid;
  gap: 4px;
}
.pick-canvas {
  height: 220px;
  min-width: 0;
  background: var(--yz-bg);
  border: 1px solid var(--yz-border);
  cursor: crosshair;
}
</style>
