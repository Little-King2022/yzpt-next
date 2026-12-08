<script setup lang="ts">
import { computed, ref } from 'vue'
import { useWorkbench } from '../../stores/workbench'
import { useAgentic } from '../../agentic/workspace'
import { t } from '../../app/i18n'
import { api, homeScope, modelopsScope, scopeHeader, unwrap } from '../../api/client'
import type { components } from '../../api/schema'
import AuthorizedImage from '../../agentic/AuthorizedImage.vue'
import OfficeArtifact from '../../agentic/OfficeArtifact.vue'
const props = defineProps<{ artifact: Record<string, unknown> }>()
const workbench = useWorkbench(),
  panel = useAgentic()
const path = computed(() =>
  String(props.artifact.path_rel || props.artifact.external_path || props.artifact.id),
)
const isImage = computed(() => /\.(png|jpe?g|webp|gif)$/i.test(path.value))
const artifactScope = computed(() =>
  homeScope.runs.has(String(props.artifact.run_id || '')) ? 'home'
    : modelopsScope.runs.has(String(props.artifact.run_id || '')) ? 'modelops' : undefined,
)
const imagePreviewSrc = computed(() =>
  `/api/v1/agent/artifacts/${String(props.artifact.id)}/preview.png?max_side=1280`,
)
async function shellAction(action: 'open' | 'show' | 'save') {
  await workbench.perform(() =>
    window.yzpt.shell.artifact(String(props.artifact.id), action, artifactScope.value || ''),
  )
}
const datasetId = computed(() =>
  typeof props.artifact.dataset_id === 'string' ? props.artifact.dataset_id : '',
)
const textPreview = ref<components['schemas']['ArtifactPreview'] | null>(null)
const supportsPreview = computed(() =>
  /\.(log|txt|json|jsonl|csv|tsv|py|ps1|md)$/i.test(path.value),
)
async function preview(offset = 0) {
  textPreview.value = unwrap(
    await api().GET('/api/v1/agent/artifacts/{artifact_id}/preview', {
      headers: scopeHeader(artifactScope.value),
      params: { path: { artifact_id: String(props.artifact.id) }, query: { offset, limit: 16384 } },
    }),
  )
}
async function open() {
  const details = unwrap(
    await api().GET('/api/v1/agent/artifacts/{artifact_id}', {
      headers: scopeHeader(artifactScope.value),
      params: { path: { artifact_id: String(props.artifact.id) } },
    }),
  )
  const observation = details.observation_id
  if (typeof observation === 'string' && !(await workbench.switchObservation(observation))) return
  if (!workbench.datasets.some((item) => item.id === datasetId.value)) return
  workbench.datasetId = datasetId.value
  workbench.openDocument('map')
  panel.show('map')
}
</script>
<template>
  <OfficeArtifact v-if="/\.(docx|xlsx|pdf)$/i.test(path)" :artifact="artifact" />
  <article v-else class="agent-artifact">
    <header>
      <strong>{{ path.split(/[\\/]/).pop() }}</strong
      ><button v-if="datasetId" class="button small" @click="workbench.perform(open)">
        {{ t('viewResult') }}</button
      ><button v-if="isImage" class="button small" @click="shellAction('show')">
        {{ t('officeShow') }}</button
      ><button v-if="isImage" class="button small" @click="shellAction('save')">
        {{ t('officeSave') }}</button
      ><button
        v-if="supportsPreview"
        class="button small"
        @click="workbench.perform(() => preview())"
      >
        {{ t('textPreview') }}
      </button>
    </header>
    <div v-if="isImage" class="artifact-img-preview">
      <AuthorizedImage :src="imagePreviewSrc" :alt="path" :scope="artifactScope" />
    </div>
    <div class="artifact-meta">
      <span class="status-tag">{{
        t(artifact.validation_state === 'validated' ? 'validated' : 'unverified')
      }}</span
      ><span class="mono muted"
        >{{ ((Number(artifact.size_bytes) || 0) / 1024).toFixed(1) }} KB</span
      >
    </div>
    <details>
      <summary>{{ t('details') }}</summary>
      <pre>{{ JSON.stringify(artifact, null, 2) }}</pre>
    </details>
    <div v-if="textPreview" class="artifact-preview">
      <pre>{{ textPreview.text }}</pre>
      <button
        v-if="textPreview.next_offset !== null"
        class="button small"
        @click="workbench.perform(() => preview(textPreview!.next_offset!))"
      >
        {{ t('nextPage') }}
      </button>
    </div>
  </article>
</template>
<style scoped>
.agent-artifact {
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  padding: 10px 12px;
  margin-bottom: 8px;
}
header,
.artifact-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: baseline;
  margin-bottom: 6px;
}
strong {
  overflow-wrap: anywhere;
}
details {
  font-size: 11px;
  color: var(--yz-muted);
}
.artifact-img-preview {
  margin: 6px 0 8px;
  border-radius: var(--yz-radius);
  overflow: hidden;
  border: 1px solid var(--yz-border);
  background: var(--yz-subtle);
}
.artifact-img-preview :deep(img) {
  display: block;
  width: 100%;
  max-height: 360px;
  object-fit: contain;
}
pre {
  max-height: 220px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
</style>
