import { computed, ref, watch } from 'vue'
import { useWorkbench, type RecordView } from '../stores/workbench'

interface Draft {
  revision: string
  baseline: string
  value: string
}

// Metadata has its own lifecycle: moving between views keeps the draft with its record.
const drafts = new Map<string, Draft>()

export function useMetadataDraft<T>(
  kind: 'experiment' | 'observation',
  record: () => RecordView | undefined,
  encode: () => T,
  decode: (value: T) => void,
  fromRecord: (record: RecordView) => T,
) {
  const workspace = useWorkbench()
  const key = computed(() =>
    record() && workspace.workspace.path
      ? JSON.stringify(['yzpt.metadata.v1', workspace.workspace.path, kind, record()!.id])
      : '',
  )
  const baseline = ref('')
  const revision = ref('')
  const payload = computed(() => JSON.stringify(encode()))
  const dirty = computed(() => !!baseline.value && payload.value !== baseline.value)
  const conflict = computed(() => dirty.value && revision.value !== record()?.updated_at)
  let activeKey = ''
  let restoring = false

  function persist(value?: Draft, target = activeKey) {
    if (!target) return
    if (value) drafts.set(target, value)
    else drafts.delete(target)
    try {
      if (value) localStorage.setItem(target, JSON.stringify(value))
      else localStorage.removeItem(target)
    } catch {
      // The in-memory draft remains available during this session.
    }
  }
  function read(target: string): Draft | undefined {
    if (drafts.has(target)) return drafts.get(target)
    try {
      return JSON.parse(localStorage.getItem(target) || 'null') || undefined
    } catch {
      return undefined
    }
  }
  function restore(value: Draft) {
    restoring = true
    try {
      decode(JSON.parse(value.value) as T)
      baseline.value = value.baseline
      revision.value = value.revision
    } finally {
      restoring = false
    }
  }
  function reset(saved = record()) {
    if (!saved || !activeKey) return
    persist()
    const value = JSON.stringify(fromRecord(saved))
    restore({ revision: saved.updated_at, baseline: value, value })
  }

  watch(
    [key, record],
    ([next, saved]) => {
      if (activeKey === next && dirty.value) return
      activeKey = next
      baseline.value = ''
      if (!saved || !next) return
      const draft = read(next)
      if (draft) restore(draft)
      else reset(saved)
    },
    { immediate: true, flush: 'sync' },
  )
  watch(
    payload,
    (value) => {
      if (restoring || !baseline.value || activeKey !== key.value) return
      persist(
        dirty.value ? { revision: revision.value, baseline: baseline.value, value } : undefined,
      )
    },
    { flush: 'sync' },
  )

  return {
    dirty,
    conflict,
    revision,
    reset,
    // Only clear the exact draft that was submitted. Navigation can occur during a save.
    saved(target: string, submitted: string, updated: RecordView) {
      if (read(target)?.value !== submitted) return
      persist(undefined, target)
      if (target === activeKey && payload.value === submitted) reset(updated)
    },
    capture: () => [activeKey, payload.value] as const,
  }
}
