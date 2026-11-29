/**
 * Pointer-driven reordering for explorer lists. Items share `data-sort-group` and carry
 * `data-sort-id`; an optional `[data-sort-anchor]` child decides before/after (an expanded
 * experiment uses its header, not its whole block). A plain click never starts a drag.
 */
const THRESHOLD = 5
const EDGE = 28

interface Session {
  group: string
  id: string
  pointerId: number
  startX: number
  startY: number
  dragging: boolean
  scroller: HTMLElement | null
  y: number
  frame: number
  target: string[] | null
  drop: (ids: string[]) => unknown
}
let session: Session | null = null

function items(group: string) {
  return [...document.querySelectorAll<HTMLElement>(`[data-sort-group="${CSS.escape(group)}"]`)]
}
function anchorRect(item: HTMLElement) {
  return (
    item.querySelector<HTMLElement>(':scope > [data-sort-anchor]') ?? item
  ).getBoundingClientRect()
}
function clearMarks() {
  for (const node of document.querySelectorAll('[data-drop]')) node.removeAttribute('data-drop')
}
function scrollerOf(element: HTMLElement) {
  return element.closest<HTMLElement>('[data-sort-scroll]')
}

function update() {
  if (!session?.dragging) return
  const list = items(session.group),
    ids = list.map((item) => item.dataset.sortId!),
    others = list.filter((item) => item.dataset.sortId !== session!.id)
  const index = others.filter((item) => {
    const rect = anchorRect(item)
    return rect.top + rect.height / 2 < session!.y
  }).length
  const next = others.map((item) => item.dataset.sortId!)
  next.splice(index, 0, session.id)
  clearMarks()
  if (next.join('\n') === ids.join('\n')) {
    session.target = null
    return
  }
  session.target = next
  if (index < others.length) others[index].setAttribute('data-drop', 'before')
  else others[others.length - 1]?.setAttribute('data-drop', 'after')
}

function autoscroll() {
  if (!session?.dragging) return
  const scroller = session.scroller
  if (scroller) {
    const rect = scroller.getBoundingClientRect()
    const step =
      session.y < rect.top + EDGE
        ? -Math.ceil((rect.top + EDGE - session.y) / 3)
        : session.y > rect.bottom - EDGE
          ? Math.ceil((session.y - rect.bottom + EDGE) / 3)
          : 0
    if (step) {
      scroller.scrollTop += step
      update()
    }
  }
  session.frame = requestAnimationFrame(autoscroll)
}

function swallowClick(event: MouseEvent) {
  event.preventDefault()
  event.stopPropagation()
}

function finish(commit: boolean) {
  const current = session
  if (!current) return
  session = null
  window.removeEventListener('pointermove', move, true)
  window.removeEventListener('pointerup', up, true)
  window.removeEventListener('pointercancel', cancel, true)
  window.removeEventListener('keydown', key, true)
  window.removeEventListener('blur', cancel)
  cancelAnimationFrame(current.frame)
  clearMarks()
  document.documentElement.classList.remove('sorting')
  for (const node of document.querySelectorAll('.sort-source')) node.classList.remove('sort-source')
  if (!current.dragging) return
  // The release still produces a click on the row underneath; it must not select it.
  window.addEventListener('click', swallowClick, { capture: true, once: true })
  setTimeout(() => window.removeEventListener('click', swallowClick, true), 0)
  if (commit && current.target) void current.drop(current.target)
}

function move(event: PointerEvent) {
  if (!session || event.pointerId !== session.pointerId) return
  session.y = event.clientY
  if (!session.dragging) {
    if (Math.hypot(event.clientX - session.startX, event.clientY - session.startY) < THRESHOLD)
      return
    session.dragging = true
    document.documentElement.classList.add('sorting')
    items(session.group)
      .find((item) => item.dataset.sortId === session!.id)
      ?.classList.add('sort-source')
    session.frame = requestAnimationFrame(autoscroll)
  }
  event.preventDefault()
  update()
}
function up(event: PointerEvent) {
  if (session && event.pointerId === session.pointerId) finish(true)
}
function cancel() {
  finish(false)
}
function key(event: KeyboardEvent) {
  if (event.key !== 'Escape' || !session?.dragging) return
  event.preventDefault()
  event.stopImmediatePropagation()
  finish(false)
}

/** Begin a potential drag on an item's row; `drop` receives the complete new id order. */
export function startSort(event: PointerEvent, drop: (ids: string[]) => unknown) {
  if (event.button !== 0 || session || event.altKey || event.ctrlKey || event.metaKey) return
  const origin = event.target as HTMLElement
  if (origin.closest('button, input, textarea, select, a, [data-no-sort]')) return
  const item = (event.currentTarget as HTMLElement).closest<HTMLElement>('[data-sort-group]')
  if (!item?.dataset.sortId || items(item.dataset.sortGroup!).length < 2) return
  session = {
    group: item.dataset.sortGroup!,
    id: item.dataset.sortId,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    dragging: false,
    scroller: scrollerOf(item),
    y: event.clientY,
    frame: 0,
    target: null,
    drop,
  }
  window.addEventListener('pointermove', move, true)
  window.addEventListener('pointerup', up, true)
  window.addEventListener('pointercancel', cancel, true)
  window.addEventListener('keydown', key, true)
  window.addEventListener('blur', cancel)
}

/** Order after moving one id: by a step (-1/+1) or to an edge ('top' / 'bottom'). */
export function moved(ids: string[], id: string, to: number | 'top' | 'bottom'): string[] | null {
  const index = ids.indexOf(id)
  if (index < 0) return null
  const target =
    to === 'top'
      ? 0
      : to === 'bottom'
        ? ids.length - 1
        : Math.max(0, Math.min(ids.length - 1, index + to))
  if (target === index) return null
  const next = ids.slice()
  next.splice(target, 0, next.splice(index, 1)[0])
  return next
}
