<script setup lang="ts">
import { formatShortcut } from '../app/shortcuts'
import { useWorkbench } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import DemoEntry from '../demo/DemoEntry.vue'

const emit = defineEmits<{ done: [] }>()
const store = useWorkbench(),
  commands = useCommands()
const basename = (path: string) => path.split(/[\\/]/).filter(Boolean).at(-1) || path
async function command(id: string) {
  emit('done')
  await commands.execute(id)
}
async function openRecent(path: string) {
  emit('done')
  await store.perform(() => store.openRecentWorkspace(path))
}
</script>
<template>
  <div class="launcher">
    <div class="launcher-actions">
      <button class="launcher-tile primary" @click="command('project.new')">
        <Icon name="folder_add" :size="28" /><span>{{ t('newProject') }}</span
        ><kbd>{{ formatShortcut(commands.byId['project.new'].shortcut) }}</kbd>
      </button>
      <button class="launcher-tile" @click="command('project.open')">
        <Icon name="folder_open" :size="28" /><span>{{ t('openProject') }}</span
        ><kbd>{{ formatShortcut(commands.byId['project.open'].shortcut) }}</kbd>
      </button>
    </div>
    <DemoEntry @done="emit('done')" />
    <h3 v-if="store.recent.length">{{ t('recent') }}</h3>
    <div class="recent-list">
      <button
        v-for="path in store.recent"
        :key="path"
        class="recent-item"
        :class="{ current: path === store.workspace.path }"
        @click="openRecent(path)"
      >
        <Icon name="folder" :size="20" />
        <span class="recent-text"
          ><strong>{{ basename(path) }}</strong
          ><small>{{ path }}</small></span
        >
      </button>
    </div>
  </div>
</template>
