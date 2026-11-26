<script setup lang="ts">
import type { CvTask, WorkshopView } from '../stores/modelops'
import Icon from '../app/Icon.vue'
import { mt, type ModelopsKey } from './zh-CN'

defineProps<{ task: CvTask }>()
const emit = defineEmits<{ open: [view: WorkshopView] }>()
/** Stages that have no implementation yet keep their place on the board as `wip` (D-06). */
const WIP = new Set(['monitoring'])
const VIEW: Record<string, WorkshopView | undefined> = {
  search: 'discovery',
  applicability: 'applicability',
  annotation_spec: 'annotations',
  annotation: 'annotations',
  training: 'training',
  evaluation: 'evaluation',
  registration: 'models',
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
        @click="VIEW[item.stage] && emit('open', VIEW[item.stage]!)"
      >
        <Icon :name="ICON[item.state]" :size="14" />
        <span class="name">{{ mt(item.stage as ModelopsKey) }}</span>
        <span v-if="WIP.has(item.stage) && item.state === 'pending'" class="status-tag">{{
          mt('wip')
        }}</span>
        <span v-else-if="item.count" class="count">{{ item.count }}</span>
      </button>
    </li>
  </ol>
</template>

<style scoped>
.stage-board {
  display: flex;
  gap: 3px;
  margin: 0;
  padding: 0;
  list-style: none;
  flex-wrap: wrap;
}
.stage button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 28px;
  padding: 0 6px;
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
  background: transparent;
  border-color: transparent;
}
.stage.wip .status-tag {
  padding-inline: 4px;
}
.count {
  font-variant-numeric: tabular-nums;
  color: var(--yz-faint);
}
</style>
