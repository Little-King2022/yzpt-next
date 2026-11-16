<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import TitleBar from './shell/TitleBar.vue'
import ToolLibrary from './agent/components/ToolLibrary.vue'
import StatusBar from './shell/StatusBar.vue'
import StartPage from './shell/StartPage.vue'
import Ribbon from './ribbon/Ribbon.vue'
import Dialogs from './dialogs/Dialogs.vue'
import ContextMenu from './shell/ContextMenu.vue'
import ClassicWorkbench from './workbench/ClassicWorkbench.vue'
import AgentWorkbench from './workbench/AgentWorkbench.vue'
import { useWorkbench } from './stores/workbench'
import { useWorkbenchMode } from './stores/mode'
import { t } from './app/i18n'
const store = useWorkbench(),
  mode = useWorkbenchMode(),
  initializing = ref(true)
let unsubscribe: (() => void) | undefined
watch(
  () => store.theme,
  (theme) => {
    document.documentElement.dataset.theme = theme
    document.documentElement.classList.toggle('dark', theme === 'dark')
  },
  { immediate: true },
)
onMounted(async () => {
  await store.perform(store.initialize)
  mode.initialize(store.layout)
  initializing.value = false
  unsubscribe = window.yzpt?.app.onBackendChange((ready) => {
    store.connected = ready
    if (ready) void store.perform(store.initialize)
  })
})
onUnmounted(() => {
  store.dispose()
  mode.dispose()
  unsubscribe?.()
})
</script>
<template>
  <el-config-provider
    size="small"
    :message="{ max: 3, grouping: true, placement: 'bottom', offset: 44 }"
  >
    <main class="app-shell">
      <TitleBar />
      <div v-if="initializing" class="startup"><span class="spinner" /></div>
      <template v-else-if="store.workspace.path">
        <Ribbon v-show="mode.mode === 'classic'" />
        <nav
          v-show="mode.mode === 'agent' && !mode.libraryOpen"
          class="agent-mobile-tabs segmented"
          :aria-label="t('workbenchView')"
        >
          <button
            :class="{ active: mode.narrowTab === 'conversation' }"
            @click="mode.narrowTab = 'conversation'"
          >
            {{ t('conversation') }}
          </button>
          <button :class="{ active: mode.narrowTab === 'evidence' }" @click="mode.showEvidence()">
            {{ t('evidence') }}
          </button>
        </nav>
        <ToolLibrary v-if="mode.mode === 'agent' && mode.libraryOpen" />
        <div
          v-show="mode.mode !== 'agent' || !mode.libraryOpen"
          class="shared-workbench"
          :class="{
            'agent-mode': mode.mode === 'agent',
            'show-evidence': mode.narrowTab === 'evidence',
            'evidence-closed': !mode.evidenceOpen,
          }"
        >
          <AgentWorkbench v-show="mode.mode === 'agent'" class="agent-workspace" />
          <ClassicWorkbench class="shared-evidence" :compact="mode.mode === 'agent'" />
        </div>
      </template>
      <StartPage v-else />
      <StatusBar />
      <Dialogs />
      <ContextMenu />
    </main>
  </el-config-provider>
</template>
<style scoped>
.shared-workbench {
  display: flex;
  flex: 1;
  min-height: 0;
  min-width: 0;
}
.shared-evidence {
  min-width: 0;
}
.agent-mode .shared-evidence {
  flex: 1;
  border-left: 1px solid var(--yz-border);
  margin: 10px 10px 10px 0;
  border: 1px solid var(--yz-border);
  border-radius: 12px;
  overflow: hidden;
}
.agent-workspace {
  width: 65%;
  flex: none;
  min-width: 400px;
}
.agent-mobile-tabs {
  display: none;
}
.agent-mode.evidence-closed .shared-evidence {
  display: none;
}
.agent-mode.evidence-closed .agent-workspace {
  width: 100%;
}
@media (max-width: 1450px) {
  .agent-workspace {
    width: 64%;
    min-width: 380px;
  }
}
@media (max-width: 1050px) {
  .agent-mobile-tabs {
    display: flex;
    border-radius: 0;
  }
  .agent-mode .agent-workspace {
    width: 100%;
    min-width: 0;
  }
  .agent-mode .shared-evidence {
    display: none;
  }
  .agent-mode.show-evidence .shared-evidence {
    display: flex;
  }
  .agent-mode.show-evidence .agent-workspace {
    display: none !important;
  }
}
</style>
