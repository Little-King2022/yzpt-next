import { defineStore } from 'pinia'
import { ref } from 'vue'
import { initialMode, MODE_KEY, type WorkbenchMode } from '../workbench/mode'

export const useWorkbenchMode = defineStore('workbench-mode', () => {
  const mode = ref<WorkbenchMode>('classic')
  const narrowTab = ref<'conversation' | 'evidence'>('conversation')
  const libraryOpen = ref(false)
  const evidenceOpen = ref(localStorage.getItem('yzpt.agent.evidence.v1') !== 'closed')
  function showEvidence() {
    evidenceOpen.value = true
    narrowTab.value = 'evidence'
  }
  function toggleEvidence() {
    evidenceOpen.value = !evidenceOpen.value
    narrowTab.value = evidenceOpen.value ? 'evidence' : 'conversation'
    localStorage.setItem('yzpt.agent.evidence.v1', evidenceOpen.value ? 'open' : 'closed')
  }
  const focuses = new Map<WorkbenchMode, HTMLElement>()
  let observingFocus = false
  function rememberFocus(event: FocusEvent) {
    if (event.target instanceof HTMLElement && !event.target.closest('.mode-switch'))
      focuses.set(mode.value, event.target)
  }

  function initialize(layout: Record<string, unknown> | null) {
    mode.value = initialMode(localStorage.getItem(MODE_KEY), layout)
    if (!observingFocus) {
      document.addEventListener('focusin', rememberFocus)
      observingFocus = true
    }
  }
  function change(next: WorkbenchMode) {
    if (next === mode.value) return
    const active = document.activeElement
    if (active instanceof HTMLElement && !active.closest('.mode-switch'))
      focuses.set(mode.value, active)
    const target = focuses.get(next)
    mode.value = next
    localStorage.setItem(MODE_KEY, next)
    requestAnimationFrame(() => {
      if (target?.isConnected && target.getClientRects().length)
        target.focus({ preventScroll: true })
    })
  }
  function dispose() {
    document.removeEventListener('focusin', rememberFocus)
    observingFocus = false
  }
  return {
    mode,
    narrowTab,
    libraryOpen,
    evidenceOpen,
    showEvidence,
    toggleEvidence,
    initialize,
    change,
    dispose,
  }
})
