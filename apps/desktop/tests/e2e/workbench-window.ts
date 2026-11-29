import type { ElectronApplication, Page } from '@playwright/test'

export async function workbenchWindow(app: ElectronApplication): Promise<Page> {
  const isWorkbench = (page: Page) => {
    const url = URL.parse(page.url())
    return !!url && !url.hash && (url.pathname === '/' || url.pathname.endsWith('/index.html'))
  }
  return app.windows().find(isWorkbench) ?? app.waitForEvent('window', { predicate: isWorkbench })
}
