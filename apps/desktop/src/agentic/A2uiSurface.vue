<script setup lang="ts">
import { ref, toRaw, watch } from 'vue'
import type { SurfaceContent } from './agui'
import A2uiNode from './A2uiNode.vue'
import { setPointer, type Json } from './a2ui'
import { api, unwrap } from '../api/client'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { useAgentic } from './workspace'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const props = defineProps<{ surface: SurfaceContent }>()
// Data models are JSON by protocol; reactive proxies cannot go through structuredClone.
const clone = (value: Json): Json => JSON.parse(JSON.stringify(toRaw(value) ?? {}))
const model = ref<Json>(clone(props.surface.data_model))
const submitted = ref('')
const busy = ref(false)
const workbench = useWorkbench()
const panel = useAgentic()
watch(
  () => props.surface.version,
  () => (model.value = clone(props.surface.data_model)),
)
function update(path: string, value: Json) {
  model.value = setPointer(clone(model.value), path, value)
}
async function action(name: string, source: string, context: Record<string, Json>) {
  if (busy.value) return
  busy.value = true
  try {
    const run = unwrap(
      await api().POST('/api/v1/agent/runs/{run_id}/a2ui/{surface_id}/actions', {
        params: { path: { run_id: props.surface.run_id, surface_id: props.surface.surface_id } },
        body: {
          request_id: crypto.randomUUID(),
          name,
          source_component_id: source,
          context: context as Record<string, unknown>,
        },
      }),
    )
    useRuns().upsert(run)
    submitted.value = name
  } finally {
    busy.value = false
  }
}
function entity(type: string, id: string, workspaceId?: string) {
  panel.openEntity(type, id, workspaceId)
}
</script>
<template>
  <section
    v-if="!surface.deleted"
    class="a2ui-surface"
    :class="{
      'navigation-surface': Object.values(surface.components).every(
        (node) => node.component === 'ClassicLink' || node.component === 'Column',
      ),
    }"
    :data-surface="surface.surface_id"
    :aria-label="surface.title || surface.surface_id"
  >
    <header v-if="surface.title">
      <Icon name="board" :size="15" /><strong>{{ surface.title }}</strong>
      <span v-if="submitted" class="status-tag completed">{{ t('surfaceSubmitted') }}</span>
    </header>
    <A2uiNode
      id="root"
      :components="surface.components"
      :scope="{ model, base: '' }"
      :disabled="busy"
      @update="update"
      @action="(n, s, c) => workbench.perform(() => action(n, s, c))"
      @entity="entity"
    />
  </section>
</template>
