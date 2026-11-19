<script setup lang="ts">
import { formatShortcut } from '../app/shortcuts'
import { onMounted, ref } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { t, type TextKey } from '../app/i18n'
import BrandMark from '../shell/BrandMark.vue'

const store = useWorkbench()
const about = ref<components['schemas']['About'] | null>(null)
onMounted(() =>
  store.perform(async () => {
    about.value = unwrap(await api().GET('/api/v1/about'))
  }),
)
const shortcuts: [string, TextKey][] = [
  ['Ctrl+,', 'settings'],
  ['Ctrl+N', 'newProject'],
  ['Ctrl+O', 'openProject'],
  ['Ctrl+S', 'save'],
  ['Ctrl+Z', 'undo'],
  ['Ctrl+Y', 'redo'],
  ['F2', 'rename'],
  ['Delete', 'remove'],
  ['Esc', 'cancel'],
  ['Enter', 'confirm'],
]
</script>
<template>
  <div class="about-settings">
    <header class="about-head">
      <BrandMark :size="52" />
      <div>
        <h3>{{ t('app') }}</h3>
        <span class="muted">{{ t('version') }} {{ about?.version || '—' }}</span>
      </div>
    </header>
    <div class="settings-group">
      <div class="settings-row">
        <span>GPU</span><span class="tabular">{{ store.gpu }}</span>
      </div>
      <div class="settings-row">
        <span>{{ t('runtimeStack') }}</span>
        <span class="muted">Electron · Vue 3 · FastAPI · OpenLayers · GDAL · ONNX Runtime</span>
      </div>
    </div>
    <h3 class="about-section">{{ t('keyboardShortcuts') }}</h3>
    <div class="settings-group shortcut-grid">
      <div v-for="[key, label] in shortcuts" :key="key" class="settings-row">
        <span>{{ t(label) }}</span
        ><kbd>{{ formatShortcut(key) }}</kbd>
      </div>
    </div>
  </div>
</template>
<style scoped>
.about-head {
  display: flex;
  align-items: center;
  gap: 16px;
  margin: 8px 0 20px;
}
.about-head h3 {
  margin: 0 0 2px;
  font-size: var(--yz-fs-lg);
  font-weight: 600;
}
.about-section {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--yz-muted);
  margin: 22px 0 8px;
}
.tabular {
  font-variant-numeric: tabular-nums;
}
.shortcut-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
}
.shortcut-grid .settings-row {
  min-height: 40px;
}
.shortcut-grid .settings-row:nth-child(odd) {
  border-right: 1px solid var(--yz-border);
}
.shortcut-grid .settings-row:nth-last-child(-n + 2) {
  border-bottom: 0;
}
kbd {
  font-size: 11px;
}
</style>
