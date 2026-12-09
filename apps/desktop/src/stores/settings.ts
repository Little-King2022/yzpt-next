import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { confirmAction } from '../app/confirm'
import { t } from '../app/i18n'

export type SettingsTab =
  'bot' | 'channels' | 'model' | 'mcp-server' | 'speech' | 'memory' | 'appearance' | 'general' | 'about'

/** One settings window for both workbench modes; opened from the title bar or Ctrl+,. */
export const useSettingsDialog = defineStore('settingsDialog', () => {
  const visible = ref(false),
    tab = ref<SettingsTab>('model')
  const dirtyPages = ref<SettingsTab[]>([])
  const savingPages = ref<SettingsTab[]>([])
  let closing = false
  function markDirty(page: SettingsTab, dirty: boolean) {
    dirtyPages.value = dirty
      ? [...new Set([...dirtyPages.value, page])]
      : dirtyPages.value.filter((item) => item !== page)
  }
  function markSaving(page: SettingsTab, saving: boolean) {
    savingPages.value = saving
      ? [...new Set([...savingPages.value, page])]
      : savingPages.value.filter((item) => item !== page)
  }
  async function close(): Promise<boolean> {
    if (closing || savingPages.value.length) return false
    closing = true
    try {
      if (dirtyPages.value.length) {
        await confirmAction(t('settingsDiscardChanges'), '', {
          confirmButtonText: t('discard'),
          cancelButtonText: t('keepEditing'),
          type: 'warning',
        })
      }
      // A request may have started while the discard confirmation was open.
      if (savingPages.value.length) return false
      visible.value = false
      dirtyPages.value = []
      return true
    } catch {
      return false
    } finally {
      closing = false
    }
  }
  const open = computed({
    get: () => visible.value,
    set: (value: boolean) => {
      if (value) visible.value = true
      else void close()
    },
  })
  function show(next?: SettingsTab) {
    if (next) tab.value = next
    open.value = true
  }
  function toggle() {
    open.value = !open.value
  }
  return { open, tab, show, toggle, close, dirtyPages, markDirty, savingPages, markSaving }
})
