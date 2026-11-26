<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { authorizedFetch } from '../api/client'
import { t } from '../app/i18n'
/** Images from the local backend need the bearer token, so they load as object URLs. */
const props = defineProps<{ src: string; alt?: string; scope?: string }>()
const url = ref('')
const failed = ref(false)
let current = ''
watch(
  () => [props.src, props.scope] as const,
  async ([src, scope], _, onCleanup) => {
    let active = true
    const controller = new AbortController()
    onCleanup(() => {
      active = false
      controller.abort()
    })
    if (current) URL.revokeObjectURL(current)
    current = url.value = ''
    failed.value = false
    if (src.startsWith('data:')) {
      url.value = src
      return
    }
    try {
      const response = await authorizedFetch(src, {
        signal: controller.signal,
        headers: scope === 'home' || scope === 'modelops' ? { 'X-Agent-Scope': scope } : {},
      })
      if (!response.ok) throw new Error(String(response.status))
      const blob = await response.blob()
      if (!active) return
      const next = URL.createObjectURL(blob)
      if (current) URL.revokeObjectURL(current)
      current = url.value = next
    } catch {
      if (active) failed.value = true
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => current && URL.revokeObjectURL(current))
</script>
<template>
  <img v-if="url && !failed" :src="url" :alt="alt || ''" @error="failed = true" />
  <span v-else-if="failed" class="image-fallback" role="img" :aria-label="t('previewFailed')">{{
    t('previewFailed')
  }}</span>
  <span v-else class="image-fallback" role="img" :aria-label="alt || ''" />
</template>
<style scoped>
.image-fallback {
  display: block;
  width: 100%;
  aspect-ratio: 4 / 3;
  background: var(--yz-subtle);
  border-radius: var(--yz-radius);
}
</style>
