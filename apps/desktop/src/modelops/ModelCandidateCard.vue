<script setup lang="ts">
import Icon from '../app/Icon.vue'
import { useAgentic } from '../agentic/workspace'
import { mt } from './zh-CN'

defineProps<{ name: string; family: string; status: string; metricLabel?: string; metricValue?: string; taskId?: string }>()
</script>

<template>
  <article class="ou-model-candidate">
    <header><Icon name="cube" :size="17" /><strong>{{ name }}</strong><span class="status-tag">{{ family }}</span></header>
    <div class="facts"><span>{{ status }}</span><strong v-if="metricValue">{{ metricLabel }} {{ metricValue }}</strong></div>
    <button v-if="taskId" type="button" class="button small" @click="useAgentic().openEntity('cv_task', taskId)">{{ mt('openWorkshop') }}</button>
  </article>
</template>

<style scoped>
.ou-model-candidate { display: grid; gap: 9px; justify-items: start; padding: 11px 12px; border: 1px solid var(--yz-border); border-radius: var(--yz-radius-lg); background: var(--yz-panel); }
header,.facts { display: flex; align-items: center; gap: 7px; }.facts { color: var(--yz-muted); font-size: var(--yz-fs-xs); }.facts strong { color: var(--yz-text); }
</style>
