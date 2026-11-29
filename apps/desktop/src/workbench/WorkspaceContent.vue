<script setup lang="ts">
import { ref } from 'vue'
import AgenticWorkspace from '../agentic/AgenticWorkspace.vue'
import Ribbon from '../ribbon/Ribbon.vue'
import { afterPaint } from '../shell/launch'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import ClassicWorkbench from './ClassicWorkbench.vue'

const store = useWorkbench(),
  mode = useWorkbenchMode()
const agentic = ref<InstanceType<typeof AgenticWorkspace>>()
const classic = ref<InstanceType<typeof ClassicWorkbench>>()

async function prepareStartup(signal: AbortSignal) {
  if (mode.mode === 'agentic') await agentic.value?.whenRefreshed()
  if (signal.aborted) return
  // Dockview and teleported views need layout before we can tell which panels are visible.
  await afterPaint()
  if (!signal.aborted) await classic.value?.prepareVisibleFrame(signal)
}
defineExpose({ prepareStartup })
</script>

<template>
  <div class="workspace-content">
    <Ribbon v-if="store.workspace.path" v-show="mode.mode === 'classic'" />
    <div class="shared-workbench" :class="{ 'agentic-mode': mode.mode === 'agentic' }">
      <AgenticWorkspace v-show="mode.mode === 'agentic'" ref="agentic" />
      <Teleport
        v-if="store.workspace.path"
        defer
        to="#agentic-map-slot"
        :disabled="mode.mode !== 'agentic'"
      >
        <ClassicWorkbench ref="classic" class="shared-evidence" :compact="mode.mode === 'agentic'" />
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
</style>
