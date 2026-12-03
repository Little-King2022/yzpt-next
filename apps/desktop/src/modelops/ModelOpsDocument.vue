<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from '../app/Icon.vue'
import { useModelops, type CvTask } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import TaskList from './TaskList.vue'
import WorkshopBody from './WorkshopBody.vue'
import NewTaskDialog from './dialogs/NewTaskDialog.vue'
import { mt } from './zh-CN'

/** Classic document of the model workshop: the same views without the CV Agent dock. */
const store = useModelops(),
  workbench = useWorkbench()
const creating = ref(false)
onMounted(() => void workbench.perform(store.attach))
onBeforeUnmount(() => store.detach())
function choose(task: CvTask) {
  store.section = 'tasks'
  void workbench.perform(() => store.select(task.id))
}
</script>

<template>
  <div class="modelops-document">
    <aside class="tasks">
      <button
        type="button"
        class="library-entry"
        :class="{ active: store.section === 'models' }"
        data-nav="modelops-library"
        @click="store.openModels()"
      >
        <Icon name="cube" :size="16" />
        <span class="entry-title">{{ mt('models') }}</span>
        <span v-if="store.loaded" class="count">{{ store.models.length }}</span>
      </button>
      <button
        type="button"
        class="library-entry"
        :class="{ active: store.section === 'image-studies' }"
        data-nav="image-studies"
        @click="store.openImageStudies()"
      >
        <Icon name="image_multiple" :size="16" /><span>{{ mt('imageStudies') }}</span>
      </button>
      <TaskList compact @select="choose" @create="creating = true" />
    </aside>
    <WorkshopBody @create="creating = true" />
    <NewTaskDialog v-model="creating" @created="choose" />
  </div>
</template>

<style scoped>
.modelops-document {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  height: 100%;
  min-height: 0;
  background: var(--yz-panel);
}
.tasks {
  display: grid;
  align-content: start;
  gap: 6px;
  min-height: 0;
  overflow: auto;
  padding: 6px;
  border-right: 1px solid var(--yz-border);
}
.library-entry {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 32px;
  padding: 0 8px;
  border: 0;
  border-radius: var(--yz-radius);
  background: transparent;
  color: var(--yz-text);
  font-size: var(--yz-fs-sm);
  text-align: left;
  cursor: pointer;
}
.library-entry:hover {
  background: var(--yz-hover);
}
.library-entry.active {
  background: var(--yz-selected);
  color: var(--yz-accent);
}
.library-entry .count {
  margin-left: auto;
  color: var(--yz-faint);
  font-size: var(--yz-fs-xs);
  font-variant-numeric: tabular-nums;
}
</style>
