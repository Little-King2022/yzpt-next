/** Read-only browser harness for the shared Classic study document. The caller supplies preload. */
import { createApp, defineComponent, h } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import '../../src/app/style.css'
import '../../src/ui/ui.css'
import '../../src/ui/element.css'
import View from '../../src/modelops/ModelOpsDocument.vue'
import ModelOpsPage from '../../src/modelops/ModelOpsPage.vue'
import OpenUiSurface from '../../src/agentic/OpenUiSurface.vue'
import type { SurfaceContent } from '../../src/agentic/agui'
import { connect, api, unwrap } from '../../src/api/client'
import { useModelops } from '../../src/stores/modelops'
import { useWorkbenchMode } from '../../src/stores/mode'
import { applyAppearance, cachedAppearance } from '../../src/app/appearance'

await connect()
await applyAppearance(cachedAppearance())
const pinia = createPinia()
const runId = new URLSearchParams(location.search).get('run')
const run = runId ? unwrap(await api().GET('/api/v1/agent/runs/{run_id}', {
  params: { path: { run_id: runId } }, headers: { 'X-Agent-Scope': 'home' },
})) : undefined
const Root = defineComponent({
  setup() {
    const mode = useWorkbenchMode()
    if (run) { mode.mode = 'agentic'; mode.modelopsOpen = false; useModelops().layout = 'agent' }
    return () => !run ? h(View) : mode.modelopsOpen
      ? h('main', { style: 'height: 100%; min-height: 0; display: flex; flex-direction: column' }, [h(ModelOpsPage)])
      : h('main', { style: 'max-width: 920px; margin: auto; padding: 24px' },
        Object.values(run.ui_surfaces ?? {}).map((surface) => h(OpenUiSurface, { surface: surface as SurfaceContent })))
  },
})
const app = createApp(Root).use(pinia).use(ElementPlus)
useModelops(pinia).section = 'image-studies'
document.documentElement.dataset.theme = 'light'
app.mount('#app')
