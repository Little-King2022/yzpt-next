<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { t } from '../app/i18n'
import {
  acquireAuthorizedImage,
  peekAuthorizedImage,
  releaseAuthorizedImage,
} from './imageCache'

/** Images from the local backend need the bearer token, cached via reference-counted object URLs. */
const props = defineProps<{ src: string; alt?: string; scope?: string }>()
const url = ref('')
const loading = ref(false)
const failed = ref(false)
let pinned: { src: string; scope?: string } | null = null

function unpin() {
  if (pinned) {
    releaseAuthorizedImage(pinned.src, pinned.scope)
    pinned = null
  }
}

watch(
  () => [props.src, props.scope] as const,
  async ([src, scope], _, onCleanup) => {
    let active = true
    const controller = new AbortController()
    onCleanup(() => {
      active = false
      controller.abort()
    })
    failed.value = false
    if (!src) {
      unpin()
      url.value = ''
      loading.value = false
      return
    }
    const cached = peekAuthorizedImage(src, scope)
    if (cached) {
      unpin()
      pinned = { src, scope }
      url.value = cached
      loading.value = false
      return
    }
    loading.value = true
    try {
      const next = await acquireAuthorizedImage(src, scope, controller.signal)
      if (!active) {
        releaseAuthorizedImage(src, scope)
        return
      }
      unpin()
      pinned = { src, scope }
      url.value = next
      loading.value = false
    } catch {
      if (active) {
        unpin()
        url.value = ''
        loading.value = false
        failed.value = true
      }
    }
  },
  { immediate: true },
)

onBeforeUnmount(unpin)
</script>

<template>
  <span v-if="url && !failed" class="auth-img-wrap" :class="{ refreshing: loading }">
    <img :src="url" :alt="alt || ''" @error="failed = true" />
    <span v-if="loading" class="img-overlay-loader" role="status" :aria-label="alt || ''">
      <span class="spinner small" />
    </span>
  </span>
  <span v-else-if="failed" class="image-fallback failed" role="img" :aria-label="t('previewFailed')">
    {{ t('previewFailed') }}
  </span>
  <span v-else class="image-fallback loading" role="status" :aria-label="alt || ''">
    <span class="spinner small" />
  </span>
</template>

<style scoped>
.auth-img-wrap {
  position: relative;
  display: contents;
}
.auth-img-wrap.refreshing {
  display: block;
  width: 100%;
  height: 100%;
}
.auth-img-wrap.refreshing img {
  opacity: 0.58;
  transition: opacity 150ms var(--yz-ease);
}
.img-overlay-loader {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: color-mix(in srgb, var(--yz-panel) 28%, transparent);
  pointer-events: none;
}
.image-fallback {
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  min-height: 84px;
  aspect-ratio: 4 / 3;
  background: var(--yz-subtle);
  border-radius: var(--yz-radius);
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.image-fallback.loading {
  background: linear-gradient(
    105deg,
    var(--yz-subtle) 25%,
    color-mix(in srgb, var(--yz-hover) 72%, var(--yz-panel)) 50%,
    var(--yz-subtle) 75%
  );
  background-size: 200% 100%;
  animation: img-shimmer 1.5s ease-in-out infinite;
}
@keyframes img-shimmer {
  0% {
    background-position: 100% 0;
  }
  100% {
    background-position: -100% 0;
  }
}
</style>
