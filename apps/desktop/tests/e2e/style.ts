import type { Page } from '@playwright/test'

/** Optional visual style for screenshot review runs: YZPT_E2E_STYLE=mineral|ink|graphite. */
export const e2eStyle = process.env.YZPT_E2E_STYLE
export const artifact = (name: string) =>
  `../../artifacts/${e2eStyle ? `styles/${e2eStyle}/` : ''}${name}.png`
export async function applyE2eStyle(page: Page) {
  if (!e2eStyle) return
  await page.waitForLoadState('domcontentloaded')
  await page.evaluate((style) => {
    localStorage.setItem(
      'yzpt.appearance',
      JSON.stringify({ style, uiFont: 'system', chatFont: 'inherit' }),
    )
  }, e2eStyle)
  await page.reload()
}
