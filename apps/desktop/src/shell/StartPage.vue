<script setup lang="ts">
import { t } from '../app/i18n'
import ProjectLauncher from './ProjectLauncher.vue'
import BrandMark from './BrandMark.vue'
import BotDockMenu from '../bot/BotDockMenu.vue'
import { useWorkbench } from '../stores/workbench'

const store = useWorkbench()
</script>
<template>
  <div class="start-page">
    <div class="start-panel">
      <header>
        <BrandMark :size="44" />
        <div>
          <h1>{{ t('app') }}</h1>
          <span>0.2.0</span>
        </div>
      </header>
      <ProjectLauncher />
      <BotDockMenu v-if="store.appearance.showPet" />
    </div>
  </div>
</template>
