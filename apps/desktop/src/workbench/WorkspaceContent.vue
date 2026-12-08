<script setup lang="ts">
import { nextTick, ref, shallowRef, watch } from 'vue'
import AgenticWorkspace from '../agentic/AgenticWorkspace.vue'
import { afterPaint, afterStartupLayout } from '../shell/launch'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t } from '../app/i18n'
import type ClassicWorkbench from './ClassicWorkbench.vue'
import type Ribbon from '../ribbon/Ribbon.vue'

const store = useWorkbench(),
  mode = useWorkbenchMode()
const classic = ref<InstanceType<typeof ClassicWorkbench>>()
const classicComponent = shallowRef<typeof ClassicWorkbench>()
const ribbonComponent = shallowRef<typeof Ribbon>()
const viewError = ref(false)
let loadingViews: Promise<void> | undefined

function loadProjectViews(): Promise<void> {
  if (classicComponent.value && ribbonComponent.value) return Promise.resolve()
  if (loadingViews) return loadingViews
  viewError.value = false
  loadingViews = Promise.all([import('./ClassicWorkbench.vue'), import('../ribbon/Ribbon.vue')])
    .then(([workbench, ribbon]) => {
      classicComponent.value = workbench.default
      ribbonComponent.value = ribbon.default
    })
    .catch((error: unknown) => {
      viewError.value = true
      throw error
    })
    .finally(() => { loadingViews = undefined })
  return loadingViews
}
watch(() => store.workspace.path, (path) => {
  if (path) void loadProjectViews().catch(() => undefined)
}, { immediate: true })

async function prepareStartup(signal: AbortSignal) {
  if (signal.aborted) return
  // A project mounts Dockview asynchronously; retain its real frame barrier before
  // checking the visible map. The home conversation only needs DOM layout here.
  if (store.workspace.path) {
    await loadProjectViews()
    if (signal.aborted) return
    await nextTick()
    await afterPaint()
    if (signal.aborted || !store.workspace.path) return
    // A missing lazy component is not evidence that the project frame is ready.
    if (!classic.value) throw new Error(t('workspaceViewFailed'))
    await classic.value.prepareVisibleFrame(signal)
  } else await afterStartupLayout(signal)
}
defineExpose({ prepareStartup })
</script>

<template>
  <div class="workspace-content">
    <component :is="ribbonComponent" v-if="store.workspace.path && ribbonComponent" v-show="mode.mode === 'classic'" />
    <div v-if="store.workspace.path && viewError" class="workspace-view-error" role="alert">
      <strong>{{ t('workspaceViewFailed') }}</strong>
      <button type="button" @click="store.perform(loadProjectViews)">{{ t('workspaceRetry') }}</button>
    </div>
    <div class="shared-workbench" :class="{ 'agentic-mode': mode.mode === 'agentic' }">
      <AgenticWorkspace v-show="mode.mode === 'agentic'" />
      <Teleport
        v-if="store.workspace.path && classicComponent"
        defer
        to="#agentic-map-slot"
        :disabled="mode.mode !== 'agentic'"
      >
        <component :is="classicComponent" ref="classic" class="shared-evidence" :compact="mode.mode === 'agentic'" />
      </Teleport>
    </div>
  </div>
</template>

<style scoped>
.workspace-content,
.shared-workbench {
  display: flex;
  flex: 1;
  min-height: 0;
  min-width: 0;
}
.workspace-content {
  flex-direction: column;
}
.shared-evidence {
  flex: 1;
  min-width: 0;
}
.workspace-view-error {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 16px;
}
</style>
