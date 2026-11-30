import { computed, nextTick, ref, watch, type Ref } from 'vue'

interface Point { x: number; y: number }
const key = 'yzpt.classic.pet-position.v2'
const oldKey = 'yzpt.classic.pet-position.v1'
const unit = (n: number) => Math.max(0, Math.min(1, n))
function savedPosition(storageKey: string): Point | null {
  try {
    const p = JSON.parse(localStorage.getItem(storageKey) || 'null')
    if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) return { x: unit(p.x), y: unit(p.y) }
  } catch { /* Local preferences may be unavailable. */ }
  return null
}

/** Store a fraction of the available travel so zoom and panel changes keep the pet in view. */
export function useClassicPetPosition(host: Ref<HTMLElement | undefined>, enabled: Ref<boolean>) {
  const position = ref<Point | null>(null)
  const dragging = ref(false)
  let press: { id: number; start: Point; grab: Point; previous: Point | null; button: HTMLElement } | undefined
  let suppressClick = false
  const floating = computed(() => enabled.value && !!position.value)
  const style = computed(() => {
    const p = position.value
    if (!floating.value || !p) return undefined
    return {
      left: p.x * 100 + 'vw',
      top: p.y * 100 + 'vh',
      transform: 'translate(' + (-100 * p.x) + '%, ' + (-100 * p.y) + '%)',
    }
  })
  function persist() {
    try {
      if (position.value) localStorage.setItem(key, JSON.stringify(position.value))
      else localStorage.removeItem(key)
      localStorage.removeItem(oldKey)
    } catch { /* The current window can still retain the position. */ }
  }
  function reset() {
    position.value = null
    persist()
  }
  function endPress(cancelled: boolean) {
    const held = press
    if (!held) return
    press = undefined
    if (dragging.value) {
      if (cancelled) position.value = held.previous
      else persist()
      suppressClick = true
    }
    dragging.value = false
    const owner = document.documentElement
    if (owner.hasPointerCapture(held.id)) owner.releasePointerCapture(held.id)
  }
  watch([host, enabled], ([root, active], _, cleanup) => {
    if (!root || !active) return
    position.value = savedPosition(key)
    if (!position.value) {
      const legacy = savedPosition(oldKey)
      const area = root.closest('.workbench, .start-page') ?? document.querySelector('.workbench')
      if (legacy && area) {
        position.value = legacy
        // Once floating, even the compact status-bar sprite has its full dimensions.
        void nextTick(() => {
          if (!root.isConnected || !enabled.value || press) return
          const box = root.getBoundingClientRect(), old = area.getBoundingClientRect()
          if (!old.width || !old.height) return
          position.value = {
            x: unit((old.left + legacy.x * (old.width - box.width)) / Math.max(1, innerWidth - box.width)),
            y: unit((old.top + legacy.y * (old.height - box.height)) / Math.max(1, innerHeight - box.height)),
          }
          persist()
        })
      }
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', cancel)
    document.documentElement.addEventListener('lostpointercapture', lostCapture)
    const blur = () => endPress(true)
    window.addEventListener('blur', blur)
    cleanup(() => {
      endPress(true)
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', cancel)
      document.documentElement.removeEventListener('lostpointercapture', lostCapture)
      window.removeEventListener('blur', blur)
    })
  }, { flush: 'post', immediate: true })

  function down(e: PointerEvent) {
    const button = (e.target as Element).closest<HTMLElement>('.pet-button')
    if (!enabled.value || !button || !e.isPrimary || e.button !== 0) return
    suppressClick = false
    const rect = button.getBoundingClientRect()
    press = {
      id: e.pointerId, start: { x: e.clientX, y: e.clientY }, previous: position.value, button,
      grab: { x: unit((e.clientX - rect.left) / rect.width), y: unit((e.clientY - rect.top) / rect.height) },
    }
  }
  function place(x: number, y: number) {
    if (!press) return
    const box = press.button.getBoundingClientRect()
    position.value = {
      x: unit((x - press.grab.x * box.width) / Math.max(1, innerWidth - box.width)),
      y: unit((y - press.grab.y * box.height) / Math.max(1, innerHeight - box.height)),
    }
  }
  function move(e: PointerEvent) {
    if (!press || press.id !== e.pointerId) return
    const { clientX: x, clientY: y } = e
    if (!dragging.value) {
      if (Math.hypot(x - press.start.x, y - press.start.y) < 5) return
      // The sprite moves into a body portal. Keep capture on an element that stays mounted.
      document.documentElement.setPointerCapture(e.pointerId)
      dragging.value = true
      // A compact status-bar trigger grows to full size once detached.
      const held = press
      void nextTick(() => { if (press === held) place(x, y) })
    }
    place(x, y)
  }
  function up(e: PointerEvent) {
    if (press?.id !== e.pointerId) return
    if (dragging.value) place(e.clientX, e.clientY)
    endPress(false)
  }
  function cancel(e: PointerEvent) {
    if (press?.id === e.pointerId) endPress(true)
  }
  function lostCapture(e: PointerEvent) {
    if (e.target === document.documentElement) cancel(e)
  }
  function click(e: MouseEvent) {
    if (suppressClick && e.detail !== 0) {
      e.preventDefault()
      e.stopImmediatePropagation()
    }
    suppressClick = false
  }
  return { style, floating, dragging, down, click, reset }
}
