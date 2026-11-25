import { computed, onScopeDispose, shallowReactive, watch } from 'vue'
import { confirmState } from '../app/confirm'

/**
 * Menus, poppers and notifications can be mounted alongside a Reka dialog.
 * Interacting with them keeps the dialog open.
 */
export function keepForFloatingUi(event: Event) {
  const target = event.target as Element | null
  if (target?.closest?.('.context-menu, .el-popper, .y-popover, .el-message')) event.preventDefault()
}

/**
 * Where a popover list mounts. Inside an Element Plus dialog it mounts in the dialog itself, so
 * the dialog's focus trap does not pull focus back and close the list; elsewhere in body.
 * Lists use fixed positioning, so the dialog's overflow does not clip them.
 */
export function popoverHost(anchor?: Element | null): HTMLElement | string {
  return (anchor?.closest('.el-dialog') as HTMLElement | null) ?? 'body'
}

const dialogBase = 3000
const openDialogs = shallowReactive<symbol[]>([])

/** Allocate an adjacent backdrop and content layer in opening order across dialog libraries. */
export function useDialogLayer(isOpen: () => boolean) {
  const dialog = Symbol()
  const remove = () => {
    const index = openDialogs.indexOf(dialog)
    if (index !== -1) openDialogs.splice(index, 1)
  }
  watch(isOpen, (open) => {
    if (open) openDialogs.push(dialog)
    else remove()
  }, { immediate: true, flush: 'sync' })
  onScopeDispose(remove)
  const layer = computed(() => dialogBase + Math.max(0, openDialogs.indexOf(dialog)) * 2)
  const canCloseOnEscape = computed(() => !confirmState.open && openDialogs.at(-1) === dialog)
  function onEscapeKeyDown(event: KeyboardEvent) {
    if (!canCloseOnEscape.value) event.preventDefault()
  }
  return { layer, canCloseOnEscape, onEscapeKeyDown }
}
