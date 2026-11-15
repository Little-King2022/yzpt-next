// SPDX-License-Identifier: AGPL-3.0-only
import { reactive } from 'vue'
import { authorizedFetch } from '../api/client'

const urls = reactive<Record<string, string>>({})
const loading = new Set<string>()

/** Object URL of a dataset thumbnail; loads lazily and caches for the session. */
export function thumbnail(datasetId: string | null | undefined) {
  if (!datasetId) return ''
  if (!urls[datasetId] && !loading.has(datasetId)) {
    loading.add(datasetId)
    void authorizedFetch(`/api/v1/datasets/${datasetId}/thumbnail`)
      .then(async (response) => {
        if (response.ok) urls[datasetId] = URL.createObjectURL(await response.blob())
      })
      .catch(() => undefined)
      .finally(() => loading.delete(datasetId))
  }
  return urls[datasetId] || ''
}
