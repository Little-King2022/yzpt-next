/**
 * The shared context menu and Element Plus poppers live outside Reka's dialog layers. Clicks in
 * them are not "outside" the dialog: keep the dialog open.
 */
export function keepForMenus(event: Event) {
  const target = event.target as Element | null
  if (target?.closest?.('.context-menu, .el-popper, .y-popover')) event.preventDefault()
}

/**
 * Where a popover list mounts. Inside an Element Plus dialog it mounts in the dialog itself, so
 * the dialog's focus trap does not pull focus back and close the list; elsewhere in body.
 * Lists use fixed positioning, so the dialog's overflow does not clip them.
 */
export function popoverHost(anchor?: Element | null): HTMLElement | string {
  return (anchor?.closest('.el-dialog') as HTMLElement | null) ?? 'body'
}
