<script setup lang="ts">
import { computed } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { featureKey } from '../app/plotFields'
import { fitPlots } from '../app/plotActions'
import { t, format } from '../app/i18n'
import { thumbnail } from '../app/thumbnails'
import Icon from '../app/Icon.vue'

interface CropItem {
  plot_id: string
  plot_code: string
  width: number
  height: number
}

const store = useWorkbench(),
  commands = useCommands()
const record = computed(() => store.activeDataset)
const items = computed(() => (record.value?.data.meta?.items || []) as CropItem[])
const count = computed(() => record.value?.data.meta?.count || items.value.length)
const source = computed(
  () =>
    store.datasets.find((item) => item.id === record.value?.data.meta?.source_dataset_id)?.name ||
    '—',
)
const size = computed(() => {
  const bytes = record.value?.data.size_bytes || 0
  return bytes > 1073741824
    ? `${(bytes / 1073741824).toFixed(2)} GB`
    : `${(bytes / 1048576).toFixed(1)} MB`
})
const saved = computed(
  () => new Set(store.collection.features.map((feature, index) => featureKey(feature, index))),
)
async function locate(item: CropItem) {
  store.selectedIds = [item.plot_id]
  await fitPlots('selection')
}
</script>
<template>
  <template v-if="record">
    <section class="inspector-section">
      <div v-if="record.data.thumbnail_rel" class="layer-thumb">
        <img :src="thumbnail(record.id, record.updated_at)" :alt="record.name" />
      </div>
      <h3 class="wrap">{{ record.name }}</h3>
    </section>
    <section class="inspector-section">
      <dl class="property-list">
        <dt>{{ t('quantity') }}</dt>
        <dd class="mono">{{ format('countPlots', count) }}</dd>
        <dt>{{ t('size') }}</dt>
        <dd class="mono">{{ size }}</dd>
        <dt>{{ t('sourceImage') }}</dt>
        <dd>{{ source }}</dd>
        <dt>{{ t('crs') }}</dt>
        <dd class="mono">{{ record.data.crs || '—' }}</dd>
      </dl>
    </section>
    <section class="inspector-section actions">
      <button class="button block" @click="commands.execute('data.reveal')">
        <Icon name="folder_open" :size="16" />{{ t('openFolder') }}
      </button>
    </section>
    <section class="inspector-section">
      <h3>
        {{ t('plotCode') }}<span class="tree-badge">{{ items.length }}</span>
      </h3>
      <div class="crop-list">
        <button
          v-for="item in items"
          :key="item.plot_id"
          class="crop-item"
          :class="{ active: store.selectedIds.includes(item.plot_id) }"
          :disabled="!saved.has(item.plot_id)"
          @click="store.perform(() => locate(item))"
        >
          <span class="mono">{{ item.plot_code }}</span>
          <span class="mono muted">{{ item.width }} × {{ item.height }} {{ t('unitPx') }}</span>
        </button>
      </div>
    </section>
  </template>
</template>
