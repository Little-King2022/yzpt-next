import GeoJSON from 'ol/format/GeoJSON'
import proj4 from 'proj4'
import { register } from 'ol/proj/proj4'
import { ElMessage } from 'element-plus'
import { api, connect, unwrap } from '../api/client'
import { useWorkbench, type Collection } from '../stores/workbench'
import { withoutNullIds } from '../map/geojson'
import { format } from './i18n'

export const keepCandidate = (feature: Collection['features'][number], threshold: number) => {
  const confidence = feature.properties?.confidence
  return typeof confidence !== 'number' || confidence >= threshold
}

export async function ensureProjection(code: string) {
  if (['EPSG:4326', 'EPSG:3857'].includes(code) || proj4.defs(code)) return
  // This module can be reloaded while the map stays mounted in the dev renderer.
  await connect()
  // WKT may contain slashes, commas and an unknown vertical CRS. Keep it out of URL paths.
  const data = unwrap(await api().POST('/api/v1/crs:resolve', { body: { crs: code } }))
  proj4.defs(code, data.definition)
  register(proj4)
}

/** Merge the reviewed candidates into the editable plot collection (undoable). */
export async function acceptPending() {
  const store = useWorkbench()
  const pending = store.pending
  if (!pending) return
  const kept = {
    ...pending,
    features: pending.features.filter((feature) => keepCandidate(feature, store.pendingThreshold)),
  }
  const crs = store.collection.features.length ? store.collection.crs : pending.crs
  await store.ensureField(crs)
  await ensureProjection(crs)
  await ensureProjection(pending.crs)
  const geojson = new GeoJSON()
  const features = geojson.readFeatures(withoutNullIds(kept), {
    dataProjection: pending.crs,
    featureProjection: crs,
  })
  const converted = geojson.writeFeaturesObject(features) as unknown as Collection
  for (const feature of converted.features) {
    const code = String(feature.properties?.field_code || '')
    if (/^F\d{2}$/.test(code) && !store.fields.some((field) => field.code === code)) {
      const field = unwrap(
        await api().POST('/api/v1/fields', {
          body: { observation_id: store.observationId, code, name: code, crs },
        }),
      )
      store.fields.push(field)
    }
  }
  converted.features.forEach((feature) => {
    delete feature.id
    feature.properties = {
      ...feature.properties,
      field_id:
        store.fields.find((field) => field.code === feature.properties?.field_code)?.id ||
        store.fieldId,
      _key: crypto.randomUUID(),
    }
  })
  store.edited({
    ...store.collection,
    crs,
    features: [...store.collection.features, ...converted.features],
  })
  store.pending = null
  ElMessage.success(format('plotsAdded', converted.features.length))
}
