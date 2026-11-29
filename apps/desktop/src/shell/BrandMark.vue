<script setup lang="ts">
import appIcon from '../../resources/app-icon.svg'

withDefaults(defineProps<{ size?: number }>(), { size: 22 })
</script>

<template>
  <img class="brand-mark" :src="appIcon" :width="size" :height="size" alt="" draggable="false" />
</template>
