import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'

export type LibraryEntry = components['schemas']['LibraryEntry']
export const useToolLibrary = defineStore('tool-library', () => {
  const entries = ref<LibraryEntry[]>([])
  const loading = ref(false)
  let generation = 0
  async function refresh() {
    const current = ++generation
    loading.value = true
    try {
      const result = unwrap(await api().GET('/api/v1/agent/library'))
      if (current === generation) entries.value = result.entries
    } finally {
      if (current === generation) loading.value = false
    }
  }
  function reset() {
    generation++
    entries.value = []
    loading.value = false
  }
  async function detail(id: string) {
    return unwrap(
      await api().GET('/api/v1/agent/library/entries/{entry_id}', {
        params: { path: { entry_id: id } },
      }),
    )
  }
  async function change(entry: LibraryEntry, action: 'enable' | 'disable' | 'delete') {
    unwrap(
      await api().POST('/api/v1/agent/library/entries/{entry_id}/change', {
        params: { path: { entry_id: entry.id } },
        body: { action, expected_revision: entry.revision },
      }),
    )
    await refresh()
  }
  return { entries, loading, refresh, reset, detail, change }
})
