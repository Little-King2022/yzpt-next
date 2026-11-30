import { defineStore } from 'pinia'
import { ref } from 'vue'

export type SettingsTab = 'bot' | 'channels' | 'model' | 'speech' | 'memory' | 'appearance' | 'general' | 'about'

/** One settings window for both workbench modes; opened from the title bar or Ctrl+,. */
export const useSettingsDialog = defineStore('settingsDialog', () => {
  const open = ref(false),
    tab = ref<SettingsTab>('model')
  function show(next?: SettingsTab) {
    if (next) tab.value = next
    open.value = true
  }
  function toggle() {
    open.value = !open.value
  }
  return { open, tab, show, toggle }
})
