<script setup lang="ts">
import { formatShortcut } from '../app/shortcuts'
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { contextMenu, closeContextMenu, type MenuEntry } from '../app/contextMenu'
import { useWorkbench } from '../stores/workbench'
import Icon from '../app/Icon.vue'
import { editContextMenu } from '../app/editMenu'

const store = useWorkbench()
const menu = ref<HTMLElement>(),
  position = ref({ left: 0, top: 0 })

watch(
  () => [contextMenu.open, contextMenu.x, contextMenu.y, contextMenu.items] as const,
  async ([open]) => {
    if (!open) return
    position.value = { left: contextMenu.x, top: contextMenu.y }
    await nextTick()
    const element = menu.value
    if (!element) return
    const { width, height } = element.getBoundingClientRect()
    const anchor = contextMenu.anchor
    const x = anchor ? anchor.center - width / 2 : contextMenu.x
    const y = anchor
      ? (anchor.bottom + height + 10 <= window.innerHeight ? anchor.bottom + 6 : anchor.top - height - 6)
      : contextMenu.y
    position.value = {
      left: Math.max(4, Math.min(x, window.innerWidth - width - 4)),
      top: Math.max(4, Math.min(y, window.innerHeight - height - 4)),
    }
    element.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({
      preventScroll: true,
    })
  },
)
function choose(item: MenuEntry) {
  if (item.disabled) return
  closeContextMenu()
  void store.perform(async () => item.run())
}
function buttons() {
  return [...(menu.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') || [])]
}
function keydown(event: KeyboardEvent) {
  if (!contextMenu.open) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopImmediatePropagation()
    closeContextMenu()
    return
  }
  const horizontal = contextMenu.layout === 'toolbar' && ['ArrowLeft', 'ArrowRight'].includes(event.key)
  if (horizontal || ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
    event.preventDefault()
    event.stopImmediatePropagation()
    const list = buttons(),
      index = list.indexOf(document.activeElement as HTMLButtonElement),
      step = event.key === 'ArrowDown' || event.key === 'ArrowRight' ? 1 : -1
    const next =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? list.length - 1
          : (index + step + list.length) % list.length
    list[next]?.focus()
    return
  }
  // Menu keys never reach the shortcuts underneath (Delete, F2 …).
  if (menu.value?.contains(document.activeElement) && event.key !== 'Tab')
    event.stopImmediatePropagation()
  if (event.key === 'Tab') {
    event.preventDefault()
    closeContextMenu()
  }
}
function outside(event: Event) {
  if (contextMenu.open && !menu.value?.contains(event.target as Node)) closeContextMenu()
}
onMounted(() => {
  window.addEventListener('keydown', keydown, true)
  window.addEventListener('contextmenu', editContextMenu)
  window.addEventListener('pointerdown', outside, true)
  window.addEventListener('wheel', outside, true)
  window.addEventListener('resize', closeContextMenu)
  window.addEventListener('blur', closeContextMenu)
})
onUnmounted(() => {
  window.removeEventListener('keydown', keydown, true)
  window.removeEventListener('contextmenu', editContextMenu)
  window.removeEventListener('pointerdown', outside, true)
  window.removeEventListener('wheel', outside, true)
  window.removeEventListener('resize', closeContextMenu)
  window.removeEventListener('blur', closeContextMenu)
})
</script>
<template>
  <Teleport to="body">
    <div
      v-if="contextMenu.open"
      ref="menu"
      class="context-menu"
      :class="{ 'context-toolbar': contextMenu.layout === 'toolbar' }"
      role="menu"
      :aria-orientation="contextMenu.layout === 'toolbar' ? 'horizontal' : 'vertical'"
      :aria-label="contextMenu.title || undefined"
      :style="{ left: `${position.left}px`, top: `${position.top}px` }"
      @contextmenu.prevent
    >
      <div v-if="contextMenu.title && contextMenu.layout === 'list'" class="context-title">{{ contextMenu.title }}</div>
      <template v-for="(item, index) in contextMenu.items" :key="index">
        <hr v-if="item.divided && index > 0" />
        <button
          :role="item.checked === undefined ? 'menuitem' : 'menuitemradio'"
          :aria-checked="item.checked"
          :aria-label="contextMenu.layout === 'toolbar' ? item.label : undefined"
          :title="contextMenu.layout === 'toolbar' ? item.label : undefined"
          :class="{ danger: item.danger, checked: item.checked }"
          :disabled="item.disabled"
          @click="choose(item)"
        >
          <Icon v-if="item.icon" :name="item.icon" :size="16" />
          <Icon v-else-if="item.checked" name="checkmark" :size="16" class="context-check" />
          <span v-else class="context-gap" />
          <span v-if="contextMenu.layout === 'list' || !item.icon">{{ item.label }}</span>
          <kbd v-if="item.shortcut">{{ formatShortcut(item.shortcut) }}</kbd>
        </button>
      </template>
    </div>
  </Teleport>
</template>

<style scoped>
.context-menu.context-toolbar {
  -webkit-app-region: no-drag;
  display: inline-flex;
  flex-direction: row;
  align-items: stretch;
  width: max-content;
  min-width: 0;
  gap: 2px;
  padding: 4px;
  border: 1px solid color-mix(in srgb, var(--yz-border) 65%, transparent);
  border-radius: 15px;
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow);
}
.context-toolbar button {
  position: relative;
  justify-content: center;
  min-width: 30px;
  min-height: 28px;
  padding: 5px 7px;
  border-radius: 9px;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  line-height: 1.15;
}
.context-toolbar button + button::before {
  content: '';
  position: absolute;
  left: -1.5px;
  height: 14px;
  width: 1px;
  background: var(--yz-border);
}
.context-toolbar button .icon { color: var(--yz-text); }
.context-toolbar button:is(:hover, :focus-visible):not(:disabled) {
  background: color-mix(in srgb, var(--yz-accent-soft) 70%, var(--yz-panel));
  color: var(--yz-accent);
}
.context-toolbar button:is(:hover, :focus-visible) .icon { color: var(--yz-accent); }
</style>
