<script setup lang="ts">
import { computed } from 'vue'
import { icons } from './icons'
import ThinkingOrbit from './ThinkingOrbit.vue'
const props = withDefaults(defineProps<{ name: string; size?: number }>(), { size: 20 })
const svg = computed(() => icons[props.name] || icons.document)
</script>
<template>
  <span
    class="icon"
    aria-hidden="true"
    :style="{ width: `${size}px`, height: `${size}px` }"
  >
    <ThinkingOrbit v-if="name === 'thinking_orbit' || name === 'thinking_orbit_done'" :done="name === 'thinking_orbit_done'" :size="size" />
    <span v-else class="icon-raw" v-html="svg" />
  </span>
</template>
<style scoped>
.icon-raw {
  display: contents;
}
</style>
