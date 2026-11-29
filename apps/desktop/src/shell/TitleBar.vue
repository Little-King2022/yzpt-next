<script setup lang="ts">
import { formatShortcut, isMac } from '../app/shortcuts'
import { useWorkbench } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import BrandMark from './BrandMark.vue'
import WorkbenchModeSwitch from './WorkbenchModeSwitch.vue'
import { useRuns } from '../stores/runs'
import { useAgent } from '../stores/agent'
import { useSettingsDialog } from '../stores/settings'
import { useDeveloper } from '../stores/developer'
import { useDemo } from '../demo/store'
import { dt } from '../demo/i18n'

const store = useWorkbench(),
  commands = useCommands()
const runs = useRuns(),
  agent = useAgent()
const quick = ['plot.save', 'plot.undo', 'plot.redo']
const settings = useSettingsDialog(),
  developer = useDeveloper()
const demo = useDemo()
</script>
<template>
  <header class="titlebar" :class="{ 'titlebar-macos': isMac }">
    <BrandMark :size="18" />
    <WorkbenchModeSwitch />
    <div class="quick-access">
      <button
        v-if="store.connected && !demo.active"
        data-testid="demo-title-enter"
        :title="dt('demo')"
        :aria-label="dt('demo')"
        :disabled="!demo.available || demo.busy || !!store.workspaceLoad || !!store.workspaceLoadError"
        @click="store.perform(demo.enter)"
      >
        <Icon name="beaker" :size="16" />
      </button>
      <button
        class="settings-button"
        :class="{ active: settings.open }"
        :title="`${t('settings')}  ${formatShortcut('Ctrl+,')}`"
        :aria-label="t('settings')"
        @click="settings.show()"
      >
        <Icon name="settings" :size="16" />
      </button>
      <button
        v-if="developer.enabled"
        data-testid="developer-title"
        :class="{ active: developer.open }"
        :title="`${t('developer')}  ${formatShortcut('Ctrl+Shift+D')}`"
        :aria-label="t('developer')"
        @click="developer.toggle()"
      >
        <Icon name="bug" :size="16" />
      </button>
      <template v-if="store.workspace.path">
        <button
          v-for="id in quick"
          :key="id"
          :title="`${t(commands.byId[id].title)}  ${formatShortcut(commands.byId[id].shortcut)}`"
          :aria-label="t(commands.byId[id].title)"
          :disabled="!commands.enabled(commands.byId[id])"
          @click="commands.execute(id)"
        >
          <Icon :name="commands.byId[id].icon" :size="16" />
        </button>
      </template>
    </div>
    <div class="title">
      <template v-if="store.workspace.project">
        <strong>{{ store.workspace.project.name }}</strong>
        <span v-if="store.activeObservation" class="title-context"
          >{{ store.activeExperiment?.name }} · {{ store.activeObservation.name }}</span
        ><span v-else-if="store.activeExperiment" class="title-context">{{
          store.activeExperiment.name
        }}</span>
        <span v-if="store.dirty" class="title-dirty" :title="t('unsaved')">●</span>
        <span class="title-separator">—</span>
      </template>
      <span>{{ t('app') }}</span>
    </div>
    <button
      v-for="handoff in runs.handoffs.filter((item) => item.active)"
      :key="handoff.id"
      class="button small handoff-return"
      @click="store.perform(() => agent.handoff('release', handoff.run_id))"
    >
      <Icon name="sparkle" :size="14" />{{ t('returnToAgent') }}
    </button>
    <button
      class="titlebar-button"
      :title="t('theme')"
      :aria-label="t('theme')"
      :disabled="!commands.enabled(commands.byId['system.theme'])"
      @click="commands.execute('system.theme')"
    >
      <Icon :name="store.theme === 'dark' ? 'weather_sunny' : 'weather_moon'" :size="16" />
    </button>
  </header>
</template>
<style scoped>
.handoff-return {
  -webkit-app-region: no-drag;
  margin-right: 10px;
  gap: 6px;
}
</style>
