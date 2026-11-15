<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
withDefaults(defineProps<{ size?: number }>(), { size: 22 })
</script>
<template>
  <svg class="brand-mark" :width="size" :height="size" viewBox="0 0 32 32" aria-hidden="true">
    <rect width="32" height="32" rx="7" fill="var(--yz-accent)" />
    <g fill="none" stroke="var(--yz-on-accent)" stroke-width="1.6" opacity="0.45">
      <path d="M7 10h18M7 16h18M7 22h18" />
    </g>
    <path
      d="M16 25V14.5c0-3.6 2.6-6.5 6.6-7-0.3 4.1-2.9 6.8-6.6 7M16 18.5c0-3-2.2-5.4-5.6-5.8 0.3 3.4 2.4 5.6 5.6 5.8"
      fill="none"
      stroke="var(--yz-on-accent)"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>
</template>
