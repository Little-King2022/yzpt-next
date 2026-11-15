<script setup lang="ts">
import { ref } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { t } from '../app/i18n'
import AppDialog from './AppDialog.vue'
import BrandMark from '../shell/BrandMark.vue'

const store = useWorkbench()
const about = ref<components['schemas']['About'] | null>(null)
async function open() {
  if (!about.value)
    await store.perform(async () => {
      about.value = unwrap(await api().GET('/api/v1/about'))
    })
}
</script>
<template>
  <AppDialog name="about" :title="t('about')" width="420px" hide-footer @open="open">
    <div class="about">
      <BrandMark :size="56" />
      <h2>{{ t('app') }}</h2>
      <dl class="property-list">
        <dt>{{ t('version') }}</dt>
        <dd class="mono">{{ about?.version || '—' }}</dd>
        <dt>GPU</dt>
        <dd class="mono">{{ store.gpu }}</dd>
      </dl>
      <p class="muted">Electron · Vue 3 · FastAPI · OpenLayers · GDAL · ONNX Runtime</p>
    </div>
  </AppDialog>
</template>
