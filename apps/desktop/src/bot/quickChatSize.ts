import { computed, ref } from 'vue'

type Size = { width: number; height: number }
const storageKey = 'yzpt.classic.pet-chat-size.v1'

export function useQuickChatSize() {
  const size = ref<Size>()
  const left = ref(false), above = ref(true)
  let drag: { id: number; x: number; y: number; box: DOMRect; above: boolean } | undefined
  function prepare(anchor: HTMLElement) {
    const box = anchor.getBoundingClientRect()
    left.value = box.left + box.width / 2 > innerWidth / 2
    above.value = box.top > innerHeight - box.bottom
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || 'null')
      size.value = saved && Number.isFinite(saved.width) && saved.width >= 160 &&
        Number.isFinite(saved.height) && saved.height >= 78 ? saved : undefined
    } catch { /* Keep the current size when storage is unavailable. */ }
  }
  function persist() {
    try {
      if (size.value) localStorage.setItem(storageKey, JSON.stringify(size.value))
      else localStorage.removeItem(storageKey)
    } catch { /* Resizing remains available in this window. */ }
  }
  function resize(box: DOMRect, top: boolean, dx: number, dy: number) {
    const maxWidth = left.value ? box.right - 12 : innerWidth - 12 - box.left
    const maxHeight = top ? box.bottom - 12 : innerHeight - 12 - box.top
    size.value = {
      width: Math.round(Math.max(160, Math.min(maxWidth, box.width + (left.value ? -dx : dx)))),
      height: Math.round(Math.max(78, Math.min(maxHeight, box.height + (top ? -dy : dy)))),
    }
  }
  function down(event: PointerEvent) {
    if (event.button !== 0 || !event.isPrimary) return
    const handle = event.currentTarget as HTMLElement
    const card = handle.closest<HTMLElement>('.quick-chat')!
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, box: card.getBoundingClientRect(), above: card.dataset.side === 'top' }
    handle.setPointerCapture(event.pointerId)
  }
  function move(event: PointerEvent) {
    if (drag?.id === event.pointerId && (event.clientX !== drag.x || event.clientY !== drag.y))
      resize(drag.box, drag.above, event.clientX - drag.x, event.clientY - drag.y)
  }
  function end(event: PointerEvent) {
    if (drag?.id !== event.pointerId) return
    drag = undefined
    persist()
  }
  function key(event: KeyboardEvent) {
    const directions: Record<string, [number, number]> = { ArrowLeft: [-12, 0], ArrowRight: [12, 0], ArrowUp: [0, -12], ArrowDown: [0, 12] }
    const step = directions[event.key]
    if (!step) return
    event.preventDefault()
    const card = (event.currentTarget as HTMLElement).closest<HTMLElement>('.quick-chat')!
    resize(card.getBoundingClientRect(), card.dataset.side === 'top', ...step)
    persist()
  }
  function reset() { size.value = undefined; persist() }
  const style = computed(() => size.value && { width: size.value.width + 'px', height: size.value.height + 'px' })
  return { style, left, above, prepare, down, move, end, key, reset }
}
