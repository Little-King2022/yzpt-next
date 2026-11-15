<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed } from 'vue'
import { icons } from './icons'
const props = withDefaults(defineProps<{ name: string; size?: number }>(), { size: 20 })
const svg = computed(() => icons[props.name] || icons.document)
</script>
<template>
  <span
    class="icon"
    aria-hidden="true"
    :style="{ width: `${size}px`, height: `${size}px` }"
    v-html="svg"
  />
</template>
