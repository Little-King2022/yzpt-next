<script setup lang="ts">
import { computed } from 'vue'
import type { Attachment } from '../stores/agent'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import AuthorizedImage from './AuthorizedImage.vue'

/** Shared attachment card; without `item` it is the placeholder of a file still uploading. */
type AttachmentCard = Pick<Attachment, 'id' | 'name'> &
  Partial<Pick<Attachment, 'kind' | 'size_bytes' | 'summary'>>
const props = defineProps<{ item?: AttachmentCard; name: string; readonly?: boolean; scope?: string }>()
defineEmits<{ remove: []; open: [] }>()

const ICONS: Record<string, string> = {
  image: 'image',
  raster: 'data_area',
  pdf: 'document',
  geojson: 'shapes',
  shapefile: 'shapes',
  vector: 'shapes',
  table: 'document_table',
  text: 'document',
  audio: 'mic',
}
const kind = computed(() => props.item?.kind || 'other')
const thumbnail = computed(() =>
  props.item && (kind.value === 'image' || kind.value === 'raster')
    ? `/api/v1/agent/attachments/${props.item.id}/preview.png?max_side=96`
    : '',
)
const extension = computed(() => /\.([A-Za-z0-9]{1,8})$/.exec(props.name)?.[1]?.toUpperCase() || '')
const size = computed(() => {
  const bytes = props.item?.size_bytes ?? 0
  if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return bytes ? `${bytes} B` : ''
})
</script>
<template>
  <li class="attachment-chip" :class="[kind, { pending: !item }]" :title="item?.summary || name">
    <button type="button" class="attachment-open" :disabled="!item" @click="$emit('open')">
      <span class="attachment-tile">
        <AuthorizedImage v-if="thumbnail" :src="thumbnail" :alt="name" :scope="scope" />
        <span v-else-if="!item" class="attachment-ring" />
        <Icon v-else :name="ICONS[kind] || 'attach'" :size="15" />
      </span>
      <span class="attachment-text">
        <span class="attachment-name">{{ name }}</span>
        <span v-if="item" class="attachment-meta">{{
          [extension, size].filter(Boolean).join(' · ')
        }}</span>
        <span v-else class="attachment-progress" role="progressbar" :aria-label="t('uploading')"
          ><span
        /></span>
      </span>
    </button>
    <button
      v-if="item && !readonly"
      type="button"
      class="attachment-remove"
      :aria-label="t('remove')"
      :title="t('remove')"
      @click="$emit('remove')"
    >
      <Icon name="dismiss" :size="11" />
    </button>
  </li>
</template>
<style scoped>
.attachment-chip {
  position: relative;
  display: flex;
  align-items: center;
  max-width: 228px;
  background: var(--yz-panel);
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  box-shadow: 0 1px 2px color-mix(in srgb, var(--yz-text) 6%, transparent);
  transition:
    border-color 160ms var(--yz-ease),
    box-shadow 160ms var(--yz-ease);
}
.attachment-chip:hover {
  border-color: var(--yz-border-strong);
  box-shadow: var(--yz-shadow-sm);
}
.attachment-open {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  padding: 4px 10px 4px 4px;
  border: 0;
  background: transparent;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
}
.attachment-open:disabled {
  cursor: default;
}
.attachment-tile {
  --tint: var(--yz-muted);
  flex: none;
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  overflow: hidden;
  border-radius: var(--yz-radius);
  color: var(--tint);
  background: color-mix(in srgb, var(--tint) 12%, transparent);
}
.image .attachment-tile,
.raster .attachment-tile {
  --tint: var(--yz-accent);
}
.pdf .attachment-tile {
  --tint: var(--yz-danger);
}
.table .attachment-tile {
  --tint: var(--yz-success, var(--yz-accent));
}
.geojson .attachment-tile,
.shapefile .attachment-tile,
.vector .attachment-tile {
  --tint: var(--yz-info, var(--yz-accent));
}
.audio .attachment-tile {
  --tint: var(--yz-warning);
}
.pending .attachment-tile {
  --tint: var(--yz-accent);
}
.attachment-tile :deep(img),
.attachment-tile :deep(.image-fallback) {
  width: 100%;
  height: 100%;
  aspect-ratio: auto;
  object-fit: cover;
  border-radius: 0;
}
.attachment-ring {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  border: 1.6px solid color-mix(in srgb, currentColor 22%, transparent);
  border-top-color: currentColor;
  animation: attachment-spin 800ms linear infinite;
}
.attachment-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 1px;
}
.attachment-name {
  font-size: 12px;
  line-height: 16px;
  color: var(--yz-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.attachment-meta {
  font-size: 10.5px;
  line-height: 13px;
  color: var(--yz-faint);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.attachment-progress {
  position: relative;
  display: block;
  width: 96px;
  height: 3px;
  margin: 5px 0 4px;
  overflow: hidden;
  border-radius: 2px;
  background: color-mix(in srgb, var(--yz-accent) 14%, transparent);
}
.attachment-progress span {
  position: absolute;
  inset: 0 auto 0 0;
  width: 40%;
  border-radius: inherit;
  background: var(--yz-accent);
  animation: attachment-indeterminate 1.1s cubic-bezier(0.65, 0, 0.35, 1) infinite;
}
.attachment-remove {
  position: absolute;
  top: -6px;
  right: -6px;
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 1px solid var(--yz-border);
  border-radius: 50%;
  background: var(--yz-panel);
  color: var(--yz-muted);
  cursor: pointer;
  opacity: 0;
  transform: scale(0.8);
  transition:
    opacity 140ms var(--yz-ease),
    transform 160ms var(--yz-ease-spring),
    color 140ms var(--yz-ease);
}
.attachment-chip:hover .attachment-remove,
.attachment-remove:focus-visible {
  opacity: 1;
  transform: none;
}
.attachment-remove:hover {
  color: var(--yz-text);
}
@keyframes attachment-spin {
  to {
    rotate: 1turn;
  }
}
@keyframes attachment-indeterminate {
  from {
    translate: -100% 0;
  }
  to {
    translate: 250% 0;
  }
}
@media (prefers-reduced-motion: reduce) {
  .attachment-ring,
  .attachment-progress span {
    animation-duration: 3s;
  }
}
</style>
