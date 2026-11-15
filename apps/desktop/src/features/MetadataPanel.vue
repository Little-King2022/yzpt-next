<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { authorizedFetch } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
const store = useWorkbench(),
  thumbnail = ref('')
watch(
  () => store.datasetId,
  async (identifier) => {
    if (thumbnail.value) URL.revokeObjectURL(thumbnail.value)
    thumbnail.value = ''
    if (identifier && store.activeDataset?.data.thumbnail_rel) {
      const response = await authorizedFetch(`/api/v1/datasets/${identifier}/thumbnail`)
      if (response.ok) thumbnail.value = URL.createObjectURL(await response.blob())
    }
  },
  { immediate: true },
)
onUnmounted(() => {
  if (thumbnail.value) URL.revokeObjectURL(thumbnail.value)
})
</script>
<template>
  <div class="metadata-panel">
    <template v-if="store.activeDataset"
      ><img v-if="thumbnail" :src="thumbnail" :alt="store.activeDataset.name" />
      <h3>{{ store.activeDataset.name }}</h3>
      <dl>
        <dt>{{ t('format') }}</dt>
        <dd>{{ store.activeDataset.data.format }}</dd>
        <dt>{{ t('crs') }}</dt>
        <dd>{{ store.activeDataset.data.crs || '—' }}</dd>
        <dt>{{ t('size') }}</dt>
        <dd>{{ (store.activeDataset.data.size_bytes / 1048576).toFixed(2) }} MB</dd>
      </dl>
      <details open>
        <summary>{{ t('details') }}</summary>
        <pre class="json-details">{{ JSON.stringify(store.activeDataset.data.meta, null, 2) }}</pre>
      </details></template
    >
    <div v-else class="inline-empty">{{ t('emptySelection') }}</div>
  </div>
</template>
