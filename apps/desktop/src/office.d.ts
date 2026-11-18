/** Upstream ships Vue 3 ESM builds without declarations for their explicit subpaths. */
declare module 'pdfjs-dist/web/pdf_viewer.mjs' {
  export { PDFViewer } from 'pdfjs-dist/types/web/pdf_viewer'
  export { EventBus } from 'pdfjs-dist/types/web/event_utils'
  export { PDFLinkService } from 'pdfjs-dist/types/web/pdf_link_service'
}
declare module '@vue-office/docx/lib/v3/vue-office-docx.mjs' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<{ src: ArrayBuffer; options?: Record<string, unknown> }>
  export default component
}
declare module '@vue-office/excel/lib/v3/vue-office-excel.mjs' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<{ src: ArrayBuffer; options?: Record<string, unknown> }>
  export default component
}
