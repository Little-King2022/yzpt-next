<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { t } from '../app/i18n'
import ProjectLauncher from './ProjectLauncher.vue'
import BrandMark from './BrandMark.vue'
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
    </div>
  </div>
</template>
