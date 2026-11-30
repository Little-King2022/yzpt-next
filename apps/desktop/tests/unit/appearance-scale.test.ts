import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  composerGlassVars,
  defaultAppearance,
  defaultComposerGlass,
  normalizeAppearance,
  normalizeComposerGlass,
  stepZoom,
  zoomShortcut,
  zoomSteps,
} from '../../src/app/appearance'
import {
  contrastOverrides,
  contrastPivots,
  contrastRatio,
  scaleContrast,
} from '../../src/app/contrast'

const css = readFileSync('src/app/style.css', 'utf8')
const block = (selector: string) => {
  const start = css.indexOf(selector + ' {')
  expect(start, selector).toBeGreaterThanOrEqual(0)
  const body = css.slice(start, css.indexOf('}', start))
  return Object.fromEntries(
    [...body.matchAll(/(--yz-[\w-]+):\s*(#[\da-f]{6})\b/g)].map((match) => [match[1], match[2]]),
  ) as Record<string, string>
}
const palettes = {
  mineral: block(':root'),
  mineralDark: block(":root[data-theme='dark']"),
  ink: block(":root[data-style='ink']"),
  inkDark: block(":root[data-style='ink'][data-theme='dark']"),
  graphite: block(":root[data-style='graphite']"),
  graphiteDark: block(":root[data-style='graphite'][data-theme='dark']"),
}

describe('contrast', () => {
  it('keeps the authored palette at 100%', () => {
    expect(contrastOverrides((token) => palettes.mineral[token], 100)).toEqual({})
    expect(scaleContrast('#535e6a', '#ffffff', 1)).toBe('#535e6a')
  })
  it.each(Object.entries(palettes))('%s defines every adjusted token and pivot', (_, palette) => {
    for (const [token, pivot] of contrastPivots) {
      expect(palette[`--yz-${token}`], token).toBeDefined()
      expect(palette[`--yz-${pivot}`], pivot).toBeDefined()
    }
  })
  it.each(Object.entries(palettes))(
    '%s default raises contrast against each surface',
    (_, palette) => {
      const overrides = contrastOverrides((token) => palette[token], defaultAppearance.contrast)
      for (const [token, pivot] of contrastPivots) {
        const name = `--yz-${token}`,
          back = palette[`--yz-${pivot}`]
        expect(contrastRatio(overrides[name], back), token).toBeGreaterThanOrEqual(
          contrastRatio(palette[name], back) - 0.01,
        )
      }
      for (const token of ['text', 'muted', 'faint', 'border', 'border-strong'])
        expect(
          contrastRatio(overrides[`--yz-${token}`], palette['--yz-panel']),
          token,
        ).toBeGreaterThan(contrastRatio(palette[`--yz-${token}`], palette['--yz-panel']))
    },
  )
  it('lowers contrast below 100%', () => {
    expect(contrastRatio(scaleContrast('#535e6a', '#ffffff', 0.8)!, '#ffffff')).toBeLessThan(
      contrastRatio('#535e6a', '#ffffff'),
    )
  })
  it('ignores values that are not plain hex colours', () => {
    expect(scaleContrast('var(--yz-panel)', '#ffffff', 1.2)).toBeUndefined()
  })
})

describe('appearance normalization', () => {
  it('defaults to raised contrast and 100% zoom', () => {
    expect(normalizeAppearance({})).toMatchObject({ contrast: 120, zoom: 100 })
  })
  it('clamps and snaps stored values', () => {
    expect(normalizeAppearance({ contrast: 400, zoom: 1000 })).toMatchObject({
      contrast: 200,
      zoom: 200,
    })
    expect(normalizeAppearance({ contrast: 112, zoom: 104 })).toMatchObject({
      contrast: 110,
      zoom: 100,
    })
    expect(normalizeAppearance({ contrast: 'x', zoom: NaN })).toMatchObject({
      contrast: 120,
      zoom: 100,
    })
  })
  it('defaults composer glass on and normalizes its parameters', () => {
    expect(normalizeAppearance({}).composerGlass).toEqual(defaultComposerGlass)
    expect(defaultComposerGlass.enabled).toBe(true)
    expect(
      normalizeComposerGlass({ enabled: false, transparency: 120, blur: -10, lighting: 63 }),
    ).toEqual({
      enabled: false,
      transparency: 85,
      blur: 0,
      lighting: 65,
    })
    expect(
      normalizeComposerGlass({
        enabled: 'yes' as unknown as boolean,
        transparency: NaN,
        blur: 17,
        lighting: Infinity,
      }),
    ).toEqual({
      enabled: true,
      transparency: defaultComposerGlass.transparency,
      blur: 18,
      lighting: defaultComposerGlass.lighting,
    })
  })
  it('derives composer glass CSS variables with safe popover opacity floor', () => {
    expect(composerGlassVars(defaultComposerGlass)).toEqual({
      '--yz-composer-fill': '70%',
      '--yz-composer-popover-fill': '82%',
      '--yz-composer-blur': '8px',
      '--yz-composer-saturate': '139%',
      '--yz-composer-light': '0.65',
      '--yz-composer-accent-sheen': '2.93%',
      '--yz-composer-accent-shadow': '6.50%',
    })
    expect(composerGlassVars({ enabled: true, transparency: 10, blur: 0, lighting: 0 })).toEqual({
      '--yz-composer-fill': '90%',
      '--yz-composer-popover-fill': '90%',
      '--yz-composer-blur': '0px',
      '--yz-composer-saturate': '100%',
      '--yz-composer-light': '0.00',
      '--yz-composer-accent-sheen': '0.00%',
      '--yz-composer-accent-shadow': '0.00%',
    })
  })
})

describe('zoom', () => {
  it('steps between browser-like stops and stops at the ends', () => {
    expect(stepZoom(100, 1)).toBe(110)
    expect(stepZoom(100, -1)).toBe(90)
    expect(stepZoom(150, 0)).toBe(100)
    expect(stepZoom(zoomSteps[0], -1)).toBe(zoomSteps[0])
    expect(stepZoom(zoomSteps.at(-1)!, 1)).toBe(zoomSteps.at(-1))
  })
  const key = (init: Partial<KeyboardEvent>) =>
    ({
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      isComposing: false,
      ...init,
    }) as KeyboardEvent
  it.each([
    [{ key: '=', code: 'Equal', ctrlKey: true }, 1],
    [{ key: '+', code: 'Equal', ctrlKey: true, shiftKey: true }, 1],
    [{ key: '+', code: 'NumpadAdd', ctrlKey: true }, 1],
    [{ key: '-', code: 'Minus', ctrlKey: true }, -1],
    [{ key: '-', code: 'NumpadSubtract', ctrlKey: true }, -1],
    [{ key: '0', code: 'Digit0', ctrlKey: true }, 0],
    [{ key: '=', code: 'Equal' }, undefined],
    [{ key: '=', code: 'Equal', ctrlKey: true, altKey: true }, undefined],
    [{ key: '=', code: 'Equal', metaKey: true }, undefined],
  ])('maps %o on Windows', (init, expected) => {
    expect(zoomShortcut(key(init), false)).toBe(expected)
  })
  it('uses CMD on macOS', () => {
    expect(zoomShortcut(key({ key: '=', code: 'Equal', metaKey: true }), true)).toBe(1)
    expect(zoomShortcut(key({ key: '=', code: 'Equal', ctrlKey: true }), true)).toBeUndefined()
  })
})
