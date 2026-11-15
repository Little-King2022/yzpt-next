import { reactive } from 'vue'
import { authorizedFetch } from '../api/client'

const urls = reactive<Record<string, string>>({})
const loading = new Set<string>()

/**
 * Object URL of a dataset thumbnail; loads lazily and caches for the session.
 * A changing `version` (for example the record's update time) refetches a regenerated thumbnail.
 */
export function thumbnail(datasetId: string | null | undefined, version = '') {
  if (!datasetId) return ''
  const key = `${datasetId}@${version}`
  if (!urls[key] && !loading.has(key)) {
    loading.add(key)
    void authorizedFetch(`/api/v1/datasets/${datasetId}/thumbnail`, { cache: 'no-cache' })
      .then(async (response) => {
        if (response.ok) urls[key] = URL.createObjectURL(await response.blob())
      })
      .catch(() => undefined)
      .finally(() => loading.delete(key))
  }
  return urls[key] || ''
}
