<script setup lang="ts">
import { ref } from 'vue'
import CalculatePanel from './CalculatePanel.vue'
import ResultsPanel from './ResultsPanel.vue'
import { pt } from './zh-CN'

const results = ref(false)
</script>
<template>
  <div class="ph-stack">
    <div class="wf-actions">
      <button class="button" :class="{ primary: !results }" @click="results = false">
        {{ pt('heightExtraction') }}
      </button>
      <button class="button" :class="{ primary: results }" @click="results = true">
        {{ pt('heightResults') }}
      </button>
    </div>
    <CalculatePanel v-show="!results" height-mode />
    <ResultsPanel v-if="results" height-only />
  </div>
</template>
