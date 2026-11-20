<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { authorizedFetch } from '../api/client'
import { useAgent } from '../stores/agent'
import Icon from '../app/Icon.vue'

const props = defineProps<{ origin: string; iconUrl: string }>()
const agent = useAgent()
const image = ref('')
const host = ref<HTMLElement>()
const seen = ref(false)
let observer: IntersectionObserver | undefined
onMounted(() => {
  observer = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return
    seen.value = true
    observer?.disconnect()
  }, { rootMargin: '64px' })
  if (host.value) observer.observe(host.value)
})
onBeforeUnmount(() => observer?.disconnect())

watch(() => [props.origin, props.iconUrl, agent.webSearchEnabled && seen.value] as const, async ([origin, iconUrl, enabled], _, onCleanup) => {
  image.value = ''
  if (!enabled) return
  const controller = new AbortController()
  let objectUrl = ''
  onCleanup(() => {
    controller.abort()
    if (objectUrl) URL.revokeObjectURL(objectUrl)
  })
  try {
    const fallback = origin + '/favicon.ico'
    for (const url of new Set([iconUrl, fallback])) {
      const result = await authorizedFetch('/api/v1/agent/web/icon?' + new URLSearchParams({ url }), {
        signal: controller.signal,
        cache: 'default',
      })
      if (!result.ok) continue
      const icon = await result.blob()
      if (controller.signal.aborted) return
      image.value = objectUrl = URL.createObjectURL(icon)
      break
    }
  } catch {
    // The link glyph is also used for sites without a favicon.
  }
}, { immediate: true })
</script>

<template>
  <span ref="host" class="web-site-icon" aria-hidden="true">
    <img v-if="image" :src="image" alt="" @error="image = ''" />
    <Icon v-else name="link" :size="11" />
  </span>
</template>

<style scoped>
.web-site-icon {
  width: 20px;
  height: 20px;
  flex: 0 0 20px;
  display: inline-grid;
  place-items: center;
  border-radius: 6px;
  color: var(--yz-muted);
  background: var(--yz-subtle);
  overflow: hidden;
}
img { width: 15px; height: 15px; object-fit: contain; }
</style>
