<script setup lang="ts">
import { formatShortcut } from '../app/shortcuts'
import { ref } from 'vue'
import { useWorkbench, dataValue } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { t, format } from '../app/i18n'
import Icon from '../app/Icon.vue'
import ProjectLauncher from '../shell/ProjectLauncher.vue'
import { useSettingsDialog } from '../stores/settings'

const emit = defineEmits<{ close: [] }>()
const store = useWorkbench(),
  commands = useCommands(),
  page = ref<'info' | 'open'>(store.workspace.path ? 'info' : 'open')
const settings = useSettingsDialog()
function openSettings(tab: 'general' | 'about') {
  emit('close')
  settings.show(tab)
}
async function run(id: string) {
  emit('close')
  await commands.execute(id)
}
</script>
<template>
  <div class="backstage" role="dialog" :aria-label="t('file')">
    <aside>
      <button
        class="back-button"
        :aria-label="t('close')"
        :title="t('close')"
        @click="emit('close')"
      >
        <Icon name="arrow_left" :size="20" />
      </button>
      <button
        :class="{ active: page === 'info' }"
        :disabled="!store.workspace.path"
        @click="page = 'info'"
      >
        <Icon name="info" :size="18" />{{ t('project') }}
      </button>
      <button @click="run('project.new')">
        <Icon name="folder_add" :size="18" />{{ t('newProject') }}
      </button>
      <button :class="{ active: page === 'open' }" @click="page = 'open'">
        <Icon name="folder_open" :size="18" />{{ t('openProject') }}
      </button>
      <button :disabled="!store.workspace.path" @click="run('project.close')">
        <Icon name="dismiss" :size="18" />{{ t('closeProject') }}
      </button>
      <div class="backstage-spacer" />
      <button @click="openSettings('general')">
        <Icon name="settings" :size="18" />{{ t('settings') }}<kbd>{{ formatShortcut('Ctrl+,') }}</kbd>
      </button>
      <button @click="openSettings('about')">
        <Icon name="info" :size="18" />{{ t('about') }}
      </button>
    </aside>
    <section v-if="page === 'info' && store.workspace.project">
      <h1>{{ store.workspace.project.name }}</h1>
      <dl class="property-list wide">
        <dt>{{ t('code') }}</dt>
        <dd>{{ store.workspace.project.code }}</dd>
        <dt>{{ t('regionCode') }}</dt>
        <dd>{{ dataValue(store.workspace.project, 'region_code') }}</dd>
        <dt>{{ t('owner') }}</dt>
        <dd>{{ dataValue(store.workspace.project, 'owner') || '—' }}</dd>
        <dt>{{ t('path') }}</dt>
        <dd class="mono">{{ store.workspace.path }}</dd>
        <dt>{{ t('experiments') }}</dt>
        <dd>{{ store.experiments.length }}</dd>
        <dt>{{ t('observations') }}</dt>
        <dd>{{ format('countObservations', store.observations.length) }}</dd>
      </dl>
      <div class="button-row">
        <button class="button" @click="run('project.properties')">
          <Icon name="folder" :size="16" />{{ t('projectProperties') }}
        </button>
      </div>
    </section>
    <section v-else>
      <h1>{{ t('openProject') }}</h1>
      <ProjectLauncher @done="emit('close')" />
    </section>
  </div>
</template>
