import { defineStore } from 'pinia'
import { ref, watch } from 'vue'

export type DeveloperTab = 'agentic' | 'backend' | 'main' | 'environment'
const TABS: DeveloperTab[] = ['agentic', 'backend', 'main', 'environment']
const KEY = 'yzpt.developer'

function saved(): boolean {
  try {
    return globalThis.localStorage?.getItem(KEY) === '1'
  } catch {
    return false
  }
}

/** True in the separate developer window (renderer mounted on the #developer route). */
export const isDeveloperWindow = () => globalThis.location?.hash === '#developer'

/**
 * Developer mode is a per-installation convenience: it unlocks DevTools in the main process and
 * the diagnostics panel (Agentic run events, backend and main-process logs, runtime paths). The
 * panel shows as a dialog in the main window or in its own window ("detached").
 */
export const useDeveloper = defineStore('developer', () => {
  const enabled = ref(saved()),
    open = ref(false),
    detached = ref(false),
    tab = ref<DeveloperTab>('agentic'),
    /** Run preselected by "inspect" actions elsewhere in the UI. */
    runId = ref('')
  const standalone = isDeveloperWindow()
  if (!standalone) {
    watch(
      enabled,
      (value) => {
        try {
          if (value) localStorage.setItem(KEY, '1')
          else localStorage.removeItem(KEY)
        } catch {
          /* Storage can be unavailable; the toggle still applies for this session. */
        }
        if (!value) open.value = false
        void window.yzpt?.dev?.setMode(value)
      },
      { immediate: true },
    )
    void window.yzpt?.dev
      ?.detached?.()
      .then((value) => (detached.value = value))
      .catch(() => undefined)
    window.yzpt?.dev?.onDetached?.((value) => {
      detached.value = value
      if (value) open.value = false
    })
  }
  function select(selection: DeveloperSelection) {
    if (selection.tab && TABS.includes(selection.tab as DeveloperTab))
      tab.value = selection.tab as DeveloperTab
    if (selection.runId) runId.value = selection.runId
  }
  function show(next?: DeveloperTab, run?: string) {
    if (!enabled.value) return
    if (detached.value) {
      void window.yzpt?.dev?.openWindow({ tab: next, runId: run })
      return
    }
    select({ tab: next, runId: run })
    open.value = true
  }
  function toggle() {
    if (!enabled.value) return
    if (detached.value) show()
    else open.value = !open.value
  }
  /** Move the panel into its own window, keeping the current tab and run. */
  async function detach() {
    if (!enabled.value) return
    open.value = false
    await window.yzpt?.dev?.openWindow({ tab: tab.value, runId: runId.value })
  }
  async function devTools() {
    if (enabled.value) await window.yzpt?.dev?.toggleTools()
  }
  return {
    enabled,
    open,
    detached,
    tab,
    runId,
    standalone,
    select,
    show,
    toggle,
    detach,
    devTools,
  }
})
