<script setup lang="ts">
import { useWorkbenchMode } from '../stores/mode'
import { t } from '../app/i18n'
const mode = useWorkbenchMode()
</script>
<template>
  <div class="segmented mode-switch" role="group" :aria-label="t('workbenchMode')">
    <button
      :class="{ active: mode.mode === 'agentic' }"
      :aria-pressed="mode.mode === 'agentic'"
      @click="mode.change('agentic')"
    >
      {{ t('agentMode') }}
    </button>
    <button
      :class="{ active: mode.mode === 'classic' }"
      :aria-pressed="mode.mode === 'classic'"
      @click="mode.change('classic')"
    >
      {{ t('classicMode') }}
    </button>
  </div>
</template>
<style scoped>
.mode-switch {
  margin-left: 12px;
  -webkit-app-region: no-drag;
  z-index: 1;
}
</style>
