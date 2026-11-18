<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { AnnotationMode, getDocument, GlobalWorkerOptions } from 'pdfjs-dist'
import type { PDFDocumentLoadingTask } from 'pdfjs-dist'
import type { PDFViewer } from 'pdfjs-dist/types/web/pdf_viewer'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import 'pdfjs-dist/web/pdf_viewer.css'

GlobalWorkerOptions.workerSrc = workerUrl
const props = defineProps<{ data: ArrayBuffer }>()
const emit = defineEmits<{ error: [] }>()
const container = ref<HTMLDivElement>(),
  pages = ref<HTMLDivElement>()
let viewer: PDFViewer | undefined, task: PDFDocumentLoadingTask | undefined
let observer: ResizeObserver | undefined,
  frame = 0,
  disposed = false

onMounted(async () => {
  try {
    // The official viewer owns virtualized pages, text selection/copy and continuous scrolling.
    const { EventBus, PDFLinkService, PDFViewer } = await import('pdfjs-dist/web/pdf_viewer.mjs')
    if (disposed || !container.value || !pages.value) return
    const eventBus = new EventBus()
    const links = new PDFLinkService({ eventBus })
    viewer = new PDFViewer({
      container: container.value,
      viewer: pages.value,
      eventBus,
      linkService: links,
      textLayerMode: 1,
      annotationMode: AnnotationMode.ENABLE,
    })
    links.setViewer(viewer)
    const fitWidth = () => {
      if (viewer?.pdfDocument && container.value?.clientWidth)
        viewer.currentScaleValue = 'page-width'
    }
    eventBus.on('pagesinit', fitWidth)
    eventBus.on('pagerendered', ({ error }: { error?: unknown }) => {
      if (error && !disposed) emit('error')
    })
    let width = 0
    observer = new ResizeObserver(([entry]) => {
      const next = Math.round(entry?.contentRect.width || 0)
      if (!next || next === width) return
      width = next
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(fitWidth)
    })
    observer.observe(container.value)
    const base = new URL('./pdfjs/', window.location.href).href
    task = getDocument({
      data: new Uint8Array(props.data.slice(0)),
      cMapUrl: `${base}cmaps/`,
      cMapPacked: true,
      standardFontDataUrl: `${base}standard_fonts/`,
      isEvalSupported: false,
    })
    const document = await task.promise
    if (disposed) return
    links.setDocument(document)
    viewer.setDocument(document)
  } catch {
    if (!disposed) emit('error')
  }
})
onBeforeUnmount(() => {
  disposed = true
  observer?.disconnect()
  cancelAnimationFrame(frame)
  // PDF.js implements null as document detachment, but its shipped declaration omits null.
  // @ts-expect-error Upstream setDocument supports null during teardown.
  viewer?.setDocument(null)
  void task?.destroy().catch(() => {})
})
</script>
<template>
  <div class="pdf-preview">
    <div ref="container" class="pdf-scroll" tabindex="0">
      <div ref="pages" class="pdfViewer" />
    </div>
  </div>
</template>
<style scoped>
.pdf-preview {
  position: relative;
  width: 100%;
  height: 68vh;
  min-width: 0;
}
.pdf-scroll {
  position: absolute;
  inset: 0;
  overflow: auto;
  background: #e4e7eb;
  user-select: text;
}
.pdf-scroll :deep(.textLayer),
.pdf-scroll :deep(.textLayer span) {
  user-select: text;
}
.pdf-scroll :deep(.textLayer ::selection) {
  background: rgba(0, 100, 255, 0.3);
}
</style>
