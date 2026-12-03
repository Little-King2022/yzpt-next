<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, unwrap } from '../api/client'
import AuthorizedImage from '../agentic/AuthorizedImage.vue'
import { useAgentic } from '../agentic/workspace'
import Icon from '../app/Icon.vue'
import {
  preferredStudyImage,
  studyFileLabel,
  studyFileUrl,
  studyTimeLabel,
  studyKindLabel,
  studySampleLabel,
  type ImageStudy,
} from './imageStudyPresentation'
import { mt } from './zh-CN'

/** Saved study links hydrate actual deliverables, including historical conversation surfaces. */
const props = defineProps<{ studyId: string; label?: string }>()
const study = ref<ImageStudy>(),
  error = ref(''),
  retry = ref(0)
const picture = computed(() => (study.value ? preferredStudyImage(study.value) : ''))
watch(
  [() => props.studyId, retry],
  async ([id], _, onCleanup) => {
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    study.value = undefined
    error.value = ''
    try {
      const result = unwrap(
        await api().GET('/api/v1/cv/image-studies/{study_id}', {
          params: { path: { study_id: id } },
          signal: controller.signal,
        }),
      )
      if (!controller.signal.aborted) study.value = result
    } catch (cause) {
      if (!controller.signal.aborted)
        error.value = cause instanceof Error ? cause.message : mt('studyLoadFailed')
    }
  },
  { immediate: true },
)
function open() {
  void useAgentic().openImageStudy(props.studyId, picture.value || undefined)
}
</script>

<template>
  <article class="study-deliverable" :data-study-id="studyId">
    <header>
      <Icon :name="study?.kind === 'analysis' ? 'data_usage' : 'image_multiple'" :size="18" />
      <strong>{{ label || study?.name || mt('studyResults') }}</strong>
      <span v-if="study" class="status-tag">{{ studyKindLabel(study) }}</span>
    </header>
    <template v-if="study">
      <div class="study-caption">
        <span>{{ studyTimeLabel(study) }}</span>
        <span>{{ studySampleLabel(study) }}</span>
      </div>
      <button
        v-if="picture"
        type="button"
        class="study-cover"
        :aria-label="`${mt('studyOpenChart')} · ${studyFileLabel(picture)}`"
        @click="open"
      >
        <AuthorizedImage
          :src="studyFileUrl(study.id, picture)"
          :alt="studyFileLabel(picture)"
          scope="modelops"
        />
        <span class="cover-caption"
          ><Icon name="arrow_maximize" :size="14" />{{ studyFileLabel(picture) }}</span
        >
      </button>
      <footer>
        <span class="study-source">{{ study.name }}</span>
        <button type="button" class="button small" @click="open">
          <Icon name="open" :size="14" />{{ mt('studyOpenResult') }}
        </button>
      </footer>
    </template>
    <div v-else-if="error" class="study-error" role="alert">
      <span>{{ error }}</span
      ><button class="button small" @click="retry++">{{ mt('studyRetry') }}</button>
    </div>
    <span v-else class="study-caption" role="status">{{ mt('studyLoading') }}</span>
  </article>
</template>

<style scoped>
.study-deliverable {
  display: grid;
  gap: 10px;
  width: 100%;
  min-width: 0;
  max-width: 840px;
  padding: 14px;
  border: 1px solid var(--yz-border);
  border-radius: 12px;
  background: var(--yz-panel);
}
header,
footer,
.study-caption,
.study-error {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
header strong {
  flex: 1;
  min-width: 120px;
  overflow-wrap: anywhere;
  font-size: var(--yz-fs-sm);
}
header > :first-child {
  color: var(--yz-accent);
}
.study-caption,
.study-source {
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.study-caption {
  justify-content: space-between;
}
.study-cover {
  position: relative;
  width: 100%;
  overflow: hidden;
  padding: 0;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  background: white;
  cursor: zoom-in;
}
.study-cover :deep(img) {
  display: block;
  width: 100%;
  max-height: 320px;
  object-fit: contain;
}
.cover-caption {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 10px;
  text-align: left;
  background: var(--yz-subtle);
  color: var(--yz-text);
  font-size: var(--yz-fs-xs);
}
footer {
  justify-content: space-between;
}
.study-source {
  min-width: 0;
  overflow-wrap: anywhere;
}
.study-error {
  color: var(--yz-danger);
  font-size: var(--yz-fs-sm);
}
</style>
