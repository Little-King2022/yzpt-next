<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useModelops, type CvTask } from '../stores/modelops'
import { useWorkbench } from '../stores/workbench'
import TaskList from './TaskList.vue'
import WorkshopBody from './WorkshopBody.vue'
import NewTaskDialog from './dialogs/NewTaskDialog.vue'

/** Classic document of the model workshop: the same views without the CV Agent dock. */
const store = useModelops(),
  workbench = useWorkbench()
const creating = ref(false)
onMounted(() => void workbench.perform(store.attach))
onBeforeUnmount(() => store.detach())
function choose(task: CvTask) {
  void workbench.perform(() => store.select(task.id))
}
</script>

<template>
  <div class="modelops-document">
    <aside class="tasks">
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
  min-height: 0;
  overflow: auto;
  padding: 6px;
  border-right: 1px solid var(--yz-border);
}
</style>
