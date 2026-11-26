<script setup lang="ts">
import type { CvTask, WorkshopView } from '../stores/modelops'
import Icon from '../app/Icon.vue'
import { mt, type ModelopsKey } from './zh-CN'

defineProps<{ task: CvTask }>()
const emit = defineEmits<{ open: [view: WorkshopView] }>()
/** Stages that have no implementation yet keep their place on the board as `wip` (D-06). */
const WIP = new Set(['applicability', 'annotation_spec', 'monitoring'])
const VIEW: Record<string, WorkshopView | undefined> = {
  search: 'discovery',
  applicability: 'discovery',
  annotation_spec: 'discovery',
  annotation: 'datasets',
  training: 'training',
  evaluation: 'evaluation',
  registration: 'models',
  monitoring: 'discovery',
}
const ICON: Record<string, string> = {
  pending: 'chevron_right',
  active: 'arrow_sync',
  done: 'checkmark_circle',
  attention: 'warning',
}
</script>

<template>
  <ol class="stage-board" :aria-label="mt('title')">
    <li
      v-for="item in task.stages"
      :key="item.stage"
      :class="['stage', item.state, { wip: WIP.has(item.stage) && item.state === 'pending' }]"
    >
      <button
        type="button"
        :disabled="!VIEW[item.stage]"
        :title="mt(item.stage as ModelopsKey)"
        @click="VIEW[item.stage] && emit('open', VIEW[item.stage]!)"
      >
        <Icon :name="ICON[item.state]" :size="14" />
        <span class="name">{{ mt(item.stage as ModelopsKey) }}</span>
        <span v-if="WIP.has(item.stage) && item.state === 'pending'" class="status-tag">{{ mt('wip') }}</span>
        <span v-else-if="item.count" class="count">{{ item.count }}</span>
      </button>
    </li>
  </ol>
</template>

<style scoped>
.stage-board {
  display: flex;
  gap: 4px;
  margin: 0;
  padding: 0;
  list-style: none;
  flex-wrap: wrap;
}
.stage button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
  color: var(--yz-muted);
  font-size: var(--yz-fs-sm);
  white-space: nowrap;
  cursor: pointer;
}
.stage button:disabled {
  cursor: default;
}
.stage button:hover:not(:disabled) {
  background: var(--yz-hover);
}
.stage.done button {
  color: var(--yz-accent);
  border-color: color-mix(in srgb, var(--yz-accent) 40%, var(--yz-border));
}
.stage.active button {
  color: var(--yz-info);
  background: var(--yz-info-soft);
}
.stage.attention button {
  color: var(--yz-warning);
  background: var(--yz-warning-soft);
}
.stage.wip button {
  opacity: 0.65;
}
.count {
  font-variant-numeric: tabular-nums;
  color: var(--yz-faint);
}
</style>
