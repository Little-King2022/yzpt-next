<script setup lang="ts">
import { computed, watch } from 'vue'
import Icon from '../app/Icon.vue'
import { useWorkbench } from '../stores/workbench'
import { useDemo, type DemoSceneId } from './store'
import { dt } from './i18n'

const demo = useDemo(),
  workbench = useWorkbench()
const definitions: { id: DemoSceneId; icon: string }[] = [
  { id: 'map', icon: 'map' },
  { id: 'plots', icon: 'grid' },
  { id: 'measurements', icon: 'table' },
  { id: 'models', icon: 'cube' },
  { id: 'pointcloud', icon: 'leaf_two' },
  { id: 'regression', icon: 'data_area' },
  { id: 'agentic', icon: 'sparkle' },
]
const scenes = computed(() =>
  definitions.map((item) => ({
    ...item,
    available: !!demo.state?.scenes?.find((scene) => scene.id === item.id)?.available,
  })),
)
watch(
  () => [workbench.connected, workbench.workspace.path] as const,
  ([connected]) => {
    if (connected) void workbench.perform(demo.refresh)
  },
  { immediate: true },
)
</script>
<template>
  <aside
    v-if="demo.active"
    class="demo-bar"
    data-testid="demo-bar"
    :aria-label="dt('demo')"
    :aria-busy="demo.busy"
  >
    <div class="demo-brand">
      <span class="demo-badge"><Icon name="beaker" :size="13" />{{ dt('demo') }}</span
      ><strong>{{ demo.state?.name }}</strong>
    </div>
    <nav class="demo-scenes" :aria-label="dt('scenes')">
      <button
        v-for="scene in scenes"
        :key="scene.id"
        type="button"
        :data-testid="`demo-scene-${scene.id}`"
        :class="{ active: demo.scene === scene.id }"
        :aria-pressed="demo.scene === scene.id"
        :disabled="!scene.available || demo.busy || !workbench.connected"
        @click="workbench.perform(() => demo.selectScene(scene.id))"
      >
        <Icon :name="scene.icon" :size="14" /><span>{{ dt(scene.id) }}</span>
      </button>
    </nav>
    <div class="demo-actions">
      <button
        type="button"
        data-testid="demo-reset"
        :disabled="demo.busy || !workbench.connected"
        @click="workbench.perform(demo.reset)"
      >
        <Icon name="arrow_clockwise" :size="14" />{{ dt('reset') }}</button
      ><button
        type="button"
        class="demo-exit"
        data-testid="demo-exit"
        :disabled="demo.busy || !workbench.connected"
        @click="workbench.perform(demo.exit)"
      >
        <Icon name="dismiss" :size="14" />{{ dt('exit') }}
      </button>
    </div>
  </aside>
</template>
<style scoped>
.demo-bar {
  display: flex;
  align-items: center;
  gap: 16px;
  flex: none;
  min-height: 43px;
  padding: 0 14px;
  border-bottom: 1px solid color-mix(in srgb, var(--yz-accent) 19%, var(--yz-border));
  background: linear-gradient(
    100deg,
    color-mix(in srgb, var(--yz-accent) 6%, var(--yz-panel)),
    var(--yz-panel)
  );
  color: var(--yz-text);
}
.demo-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
  min-width: 0;
}
.demo-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 8px;
  border-radius: 5px;
  background: var(--yz-accent);
  color: var(--yz-on-accent);
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
}
.demo-brand strong {
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  font-weight: 500;
}
.demo-scenes {
  display: flex;
  align-items: center;
  gap: 3px;
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: thin;
}
.demo-bar button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  gap: 5px;
  height: 29px;
  padding: 0 9px;
  border: 1px solid transparent;
  border-radius: 5px;
  background: transparent;
  color: var(--yz-muted);
  font: inherit;
  font-size: 11px;
  white-space: nowrap;
  cursor: pointer;
}
.demo-bar button:hover:enabled {
  background: var(--yz-hover);
  color: var(--yz-text);
}
.demo-scenes button.active {
  color: var(--yz-accent);
  border-color: color-mix(in srgb, var(--yz-accent) 19%, var(--yz-border));
  background: var(--yz-panel);
  box-shadow: 0 1px 2px color-mix(in srgb, var(--yz-text) 3%, transparent);
}
.demo-bar button:disabled {
  cursor: default;
  opacity: 0.4;
}
.demo-actions {
  display: flex;
  align-items: center;
  gap: 3px;
  flex: none;
  padding-left: 9px;
  border-left: 1px solid var(--yz-border);
}
.demo-actions .demo-exit {
  color: var(--yz-text);
}
</style>
