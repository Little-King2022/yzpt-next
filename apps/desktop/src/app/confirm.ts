import { reactive } from 'vue'

export interface ConfirmOptions {
  confirmButtonText?: string
  cancelButtonText?: string
  /** 'warning' shows the warning mark; destructive actions also pass `danger`. */
  type?: 'warning' | 'info'
  danger?: boolean
  /** Element Plus compatibility: a `--danger` class marks a destructive confirmation. */
  confirmButtonClass?: string
}

interface Pending extends ConfirmOptions {
  title: string
  message: string
  resolve: (confirmed: boolean) => void
}

export const confirmState = reactive<{ open: boolean; current: Pending | null }>({
  open: false,
  current: null,
})

/**
 * Asks for confirmation and resolves when confirmed; rejects when cancelled or dismissed, so
 * call sites keep the `try { await confirm… } catch { return }` shape.
 */
export function confirmAction(message: string, title = '', options: ConfirmOptions = {}) {
  confirmState.current?.resolve(false)
  return new Promise<void>((resolve, reject) => {
    confirmState.current = {
      ...options,
      danger: options.danger ?? !!options.confirmButtonClass?.includes('danger'),
      title,
      message,
      resolve: (confirmed) => (confirmed ? resolve() : reject(new Error('cancelled'))),
    }
    confirmState.open = true
  })
}

export function settleConfirm(confirmed: boolean) {
  const current = confirmState.current
  confirmState.open = false
  confirmState.current = null
  current?.resolve(confirmed)
}
