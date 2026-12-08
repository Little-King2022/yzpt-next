<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { authorizedFetch, scopeHeader, type AgentScope } from '../api/client'
import type { components } from '../api/schema'
import { t } from '../app/i18n'
import AuthorizedImage from './AuthorizedImage.vue'
import '@vue-office/docx/lib/v3/index.css'
import '@vue-office/excel/lib/v3/index.css'

// Explicit Vue 3 entry points avoid install-time Vue version switching.
const Word = defineAsyncComponent(() => import('@vue-office/docx/lib/v3/vue-office-docx.mjs'))
const Excel = defineAsyncComponent(() => import('@vue-office/excel/lib/v3/vue-office-excel.mjs'))
const Pdf = defineAsyncComponent(() => import('./PdfPreview.vue'))
const props = defineProps<{
  item: Pick<components['schemas']['AttachmentView'], 'id' | 'name' | 'kind' | 'media_type'>
  contentPath?: string
  scope?: AgentScope
}>()
const bytes = shallowRef<ArrayBuffer>(),
  text = ref(''),
  mediaUrl = ref('')
const loading = ref(false),
  error = ref('')
const excelContainer = ref<HTMLDivElement>()
let resizeFrame = 0
watch(excelContainer, (element, _, onCleanup) => {
  if (!element) return
  let previous = ''
  const observer = new ResizeObserver(([entry]) => {
    if (!entry) return
    const size = `${Math.round(entry.contentRect.width)}:${Math.round(entry.contentRect.height)}`
    if (!entry.contentRect.width || size === previous) return
    previous = size
    cancelAnimationFrame(resizeFrame)
    // vue-office's spreadsheet uses a window resize listener to reload its canvas in place.
    // Forward container resizing to that existing handler, preserving the sheet and selection.
    resizeFrame = requestAnimationFrame(() => window.dispatchEvent(new Event('resize')))
  })
  observer.observe(element)
  onCleanup(() => {
    observer.disconnect()
    cancelAnimationFrame(resizeFrame)
  })
})
onBeforeUnmount(() => cancelAnimationFrame(resizeFrame))
const format = computed(() => {
  if (['image', 'raster'].includes(props.item.kind)) return 'image'
  const extension = props.item.name.split('.').at(-1)?.toLowerCase() || ''
  if (extension === 'docx') return 'word'
  if (['xlsx', 'xls'].includes(extension)) return 'excel'
  if (extension === 'pdf') return 'pdf'
  if (extension === 'webm' && props.item.media_type.startsWith('audio/')) return 'audio'
  if (['mp4', 'mov', 'webm'].includes(extension)) return 'video'
  if (['mp3', 'm4a', 'wav', 'ogg'].includes(extension)) return 'audio'
  if (
    [
      'txt',
      'pptx',
      'md',
      'csv',
      'tsv',
      'json',
      'geojson',
      'log',
      'xml',
      'yaml',
      'yml',
      'ini',
      'toml',
    ].includes(extension)
  )
    return 'text'
  return 'unsupported'
})
function failed() {
  error.value = t('previewFailed')
  loading.value = false
}
watch(
  () => [props.item.id, props.contentPath, props.scope],
  async (_, __, onCleanup) => {
    const controller = new AbortController()
    let active = true,
      objectUrl = ''
    onCleanup(() => {
      active = false
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    })
    bytes.value = undefined
    text.value = mediaUrl.value = error.value = ''
    loading.value = false
    if (format.value === 'image' || format.value === 'unsupported') return
    loading.value = true
    try {
      const response = await authorizedFetch(props.contentPath || `/api/v1/agent/attachments/${props.item.id}/content`, {
        signal: controller.signal,
        headers: scopeHeader(props.scope),
      })
      if (!response.ok) throw new Error((await response.json()).title || t('previewFailed'))
      const buffer = await response.arrayBuffer()
      if (!active) return
      if (format.value === 'text') {
        const raw = new Uint8Array(buffer)
        if ((raw[0] === 255 && raw[1] === 254) || (raw[0] === 254 && raw[1] === 255))
          text.value = new TextDecoder(raw[0] === 255 ? 'utf-16le' : 'utf-16be').decode(raw)
        else {
          try {
            text.value = new TextDecoder('utf-8', { fatal: true }).decode(raw)
          } catch {
            text.value = new TextDecoder('gb18030').decode(raw)
          }
        }
      } else if (format.value === 'audio' || format.value === 'video') {
        objectUrl = URL.createObjectURL(new Blob([buffer], { type: props.item.media_type }))
        mediaUrl.value = objectUrl
      } else bytes.value = buffer
    } catch (cause) {
      if (active) error.value = cause instanceof Error ? cause.message : t('previewFailed')
    } finally {
      if (active) loading.value = false
    }
  },
  { immediate: true },
)
</script>
<template>
  <div class="attachment-preview">
    <AuthorizedImage
      v-if="format === 'image'"
      class="preview-image"
      :scope="scope"
      :src="`/api/v1/agent/attachments/${item.id}/preview.png?max_side=2048`"
      :alt="item.name"
    />
    <span
      v-else-if="loading"
      class="spinner small"
      role="status"
      :aria-label="t('previewLoading')"
    />
    <p v-else-if="error" role="alert">{{ error }}</p>
    <Word
      v-else-if="format === 'word' && bytes"
      class="office-viewer"
      :src="bytes"
      @error="format === 'word' && failed()"
    />
    <div v-else-if="format === 'excel' && bytes" ref="excelContainer" class="excel-container">
      <Excel
        class="office-viewer excel-viewer"
        :src="bytes"
        :options="{ showContextmenu: false, xls: item.name.toLowerCase().endsWith('.xls') }"
        @error="format === 'excel' && failed()"
      />
    </div>
    <Pdf v-else-if="format === 'pdf' && bytes" :data="bytes" @error="failed" />
    <pre v-else-if="format === 'text'" class="preview-text">{{ text }}</pre>
    <audio
      v-else-if="format === 'audio' && mediaUrl"
      :src="mediaUrl"
      :aria-label="item.name"
      controls
      @error="failed"
    />
    <video
      v-else-if="format === 'video' && mediaUrl"
      :src="mediaUrl"
      :aria-label="item.name"
      controls
      @error="failed"
    />
    <p v-else-if="format === 'unsupported'" class="muted">{{ t('previewUnsupported') }}</p>
  </div>
</template>
<style scoped>
.attachment-preview {
  min-width: 0;
}
.excel-container {
  min-width: 0;
  width: 100%;
}
.preview-image,
video {
  display: block;
  width: 100%;
  height: auto;
}
.office-viewer {
  height: 68vh;
  overflow: auto;
}
.preview-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 13px;
  user-select: text;
}
audio {
  max-width: 100%;
}
</style>
