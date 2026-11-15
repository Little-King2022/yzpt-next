// SPDX-License-Identifier: AGPL-3.0-only
import { ref } from 'vue'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import type { Collection } from '../stores/workbench'

export type PlotFieldDef = components['schemas']['PlotFieldInput']
const definitions = ref<PlotFieldDef[]>([])
let loaded = false

export function usePlotFields() {
  async function load(force = false) {
    if (loaded && !force) return definitions.value
    definitions.value = unwrap(await api().GET('/api/v1/plot-fields'))
    loaded = true
    return definitions.value
  }
  return { definitions, load }
}

export function resetPlotFields() {
  loaded = false
  definitions.value = []
}

export type Feature = Collection['features'][number]
export const featureKey = (feature: Feature, index: number) =>
  String(feature.id || feature.properties?._key || index)
