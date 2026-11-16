<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { authorizedFetch } from '../api/client'
/** Images from the local backend need the bearer token, so they load as object URLs. */
const props = defineProps<{ src: string; alt?: string }>()
const url = ref('')
const failed = ref(false)
let current = ''
watch(
  () => props.src,
  async (src) => {
    failed.value = false
    if (src.startsWith('data:')) {
      url.value = src
      return
    }
    try {
      const response = await authorizedFetch(src)
      if (!response.ok) throw new Error(String(response.status))
      const next = URL.createObjectURL(await response.blob())
      if (current) URL.revokeObjectURL(current)
      current = url.value = next
    } catch {
      failed.value = true
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => current && URL.revokeObjectURL(current))
</script>
<template>
  <img v-if="url && !failed" :src="url" :alt="alt || ''" />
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
