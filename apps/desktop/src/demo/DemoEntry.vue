<script setup lang="ts">
import { useWorkbench } from '../stores/workbench'
import Icon from '../app/Icon.vue'
import { useDemo } from './store'
import { dt } from './i18n'

const demo = useDemo(),
  workbench = useWorkbench()
const emit = defineEmits<{ done: [] }>()
async function enter() {
  if (await demo.enter()) emit('done')
}
</script>
<template>
  <button
    v-if="!demo.active"
    type="button"
    class="demo-entry"
    data-testid="demo-enter"
    :disabled="!demo.available || demo.busy || !workbench.connected"
    @click="workbench.perform(enter)"
  >
    <span class="demo-entry-mark"><Icon name="leaf_two" :size="23" /></span>
    <span class="demo-entry-text"
      ><strong>{{ dt('entry') }}</strong
      ><small>{{
        demo.available ? demo.state?.name : demo.state ? dt('unavailable') : dt('checking')
      }}</small></span
    >
    <span v-if="demo.available" class="demo-entry-badge">{{ dt('realData') }}</span
    ><Icon name="arrow_right" :size="16" />
  </button>
</template>
<style scoped>
.demo-entry {
  display: flex;
  align-items: center;
  gap: 13px;
  width: 100%;
  margin-top: 14px;
  padding: 14px 16px;
  border: 1px solid color-mix(in srgb, var(--yz-accent) 25%, var(--yz-border));
  border-radius: var(--yz-radius-lg);
  background: linear-gradient(
    110deg,
    color-mix(in srgb, var(--yz-accent) 7%, var(--yz-panel)),
    var(--yz-panel)
  );
  text-align: left;
  color: var(--yz-text);
  font: inherit;
  cursor: pointer;
  transition:
    border-color 0.15s,
    box-shadow 0.15s;
}
.demo-entry:hover:enabled {
  border-color: var(--yz-accent);
  box-shadow: 0 2px 12px color-mix(in srgb, var(--yz-accent) 8%, transparent);
}
.demo-entry:disabled {
  cursor: default;
  opacity: 0.65;
}
.demo-entry-mark {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  flex: none;
  border-radius: 11px;
  color: var(--yz-accent);
  background: color-mix(in srgb, var(--yz-accent) 10%, var(--yz-panel));
}
.demo-entry-text {
  display: grid;
  gap: 4px;
  min-width: 0;
}
.demo-entry-text strong {
  font-size: 13px;
  font-weight: 600;
}
.demo-entry-text small {
  color: var(--yz-muted);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.demo-entry-badge {
  margin-left: auto;
  padding: 4px 7px;
  font-size: 10px;
  color: var(--yz-accent);
  border: 1px solid color-mix(in srgb, var(--yz-accent) 18%, transparent);
  border-radius: 5px;
  white-space: nowrap;
}
.demo-entry > .icon {
  margin-left: auto;
  color: var(--yz-accent);
}
</style>
