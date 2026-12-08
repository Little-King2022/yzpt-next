<template>
  <span class="bot-avatar" aria-hidden="true"><span class="bot-avatar-face" /></span>
</template>

<style scoped>
.bot-avatar {
  --avatar-size: 28px;
  --avatar-cell: calc(var(--avatar-size) * 48 / 35);
  position: relative;
  display: inline-block;
  flex: none;
  width: var(--avatar-size);
  height: var(--avatar-size);
  overflow: hidden;
  pointer-events: none;
  filter: drop-shadow(0 1px 1px color-mix(in srgb, var(--yz-rail-accent) 16%, transparent));
  animation: avatar-float 4.8s ease-in-out infinite;
  transition: transform 180ms var(--yz-ease);
}
.bot-avatar-face {
  position: absolute;
  left: calc((var(--avatar-size) - var(--avatar-cell)) / 2);
  top: calc(var(--avatar-size) * -4 / 35);
  width: var(--avatar-cell);
  aspect-ratio: 192 / 208;
  background: url('../../../../resources/pets/xiaosui/seedy-spritesheet-v10.c613f3fce1.webp') no-repeat;
  background-size: 800% 1100%;
  image-rendering: pixelated;
  animation: avatar-blink 6.2s steps(1, end) infinite;
}
/* Crop source rows 16–156: keep the sprout and chin, without the body. */
@keyframes avatar-blink {
  0%, 44%, 50%, 100% { background-position-x: 0; }
  46% { background-position-x: calc(-1 * var(--avatar-cell)); }
  48% { background-position-x: calc(-2 * var(--avatar-cell)); }
  84%, 88% { background-position-x: calc(-6 * var(--avatar-cell)); }
}
@keyframes avatar-float {
  0%, 100% { transform: translateY(0); }
  50% { transform: translateY(-1px); }
}
:global(.bot-nav:hover .bot-avatar),
:global(.bot-nav:focus-visible .bot-avatar) {
  animation: none;
  transform: translateY(-1px);
}
:global(.bot-nav:hover .bot-avatar-face),
:global(.bot-nav:focus-visible .bot-avatar-face) {
  animation: none;
  background-position: calc(-1 * var(--avatar-cell)) 80%;
}
:root[data-motion='reduced'] .bot-avatar-face {
  animation: none;
}
:root[data-motion='reduced'] .bot-avatar {
  animation: none;
  transform: none;
  transition: none;
}
</style>
