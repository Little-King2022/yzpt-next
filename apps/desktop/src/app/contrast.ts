/**
 * Global contrast: scales the perceptual lightness distance (OKLab L) of neutral tokens from the
 * surface they sit on. 100 keeps the authored palette; higher values push text, borders and
 * surface steps further from the panel. Hue and chroma are preserved; accent and status colours
 * are left untouched so data and state colours keep their meaning.
 */

/** Token → the surface token it is read against. Pivots are never adjusted themselves. */
export const contrastPivots: readonly (readonly [string, string])[] = [
  ['bg', 'panel'],
  ['chrome', 'panel'],
  ['subtle', 'panel'],
  ['hover', 'panel'],
  ['pressed', 'panel'],
  ['selected', 'panel'],
  ['border', 'panel'],
  ['border-strong', 'panel'],
  ['text', 'panel'],
  ['muted', 'panel'],
  ['faint', 'panel'],
  ['titlebar-text', 'titlebar'],
  ['titlebar-muted', 'titlebar'],
  ['titlebar-hover', 'titlebar'],
  ['rail-text', 'rail'],
  ['rail-muted', 'rail'],
  ['rail-hover', 'rail'],
  ['rail-border', 'rail'],
  ['rail-selected-text', 'rail-selected'],
]
export const contrastTokens = contrastPivots.map(([token]) => `--yz-${token}`)

type Rgb = [number, number, number]

export function parseHex(value: string): Rgb | undefined {
  const match = /^#([\da-f]{3}|[\da-f]{6})$/i.exec(value.trim())
  if (!match) return
  const hex =
    match[1].length === 3
      ? match[1]
          .split('')
          .map((c) => c + c)
          .join('')
      : match[1]
  return [0, 2, 4].map((index) => Number.parseInt(hex.slice(index, index + 2), 16) / 255) as Rgb
}

function toHex(rgb: Rgb) {
  return (
    '#' +
    rgb
      .map((value) =>
        Math.round(Math.min(1, Math.max(0, value)) * 255)
          .toString(16)
          .padStart(2, '0'),
      )
      .join('')
  )
}

const toLinear = (value: number) =>
  value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
const toGamma = (value: number) =>
  value <= 0.0031308 ? value * 12.92 : 1.055 * Math.max(0, value) ** (1 / 2.4) - 0.055

function toOklab(rgb: Rgb): Rgb {
  const [r, g, b] = rgb.map(toLinear)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ]
}

function fromOklab([L, a, b]: Rgb): Rgb {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ].map(toGamma) as Rgb
}

/** Moves `color` away from (factor > 1) or towards (factor < 1) `pivot` in perceptual lightness. */
export function scaleContrast(color: string, pivot: string, factor: number): string | undefined {
  const front = parseHex(color),
    back = parseHex(pivot)
  if (!front || !back) return
  const [L, a, b] = toOklab(front)
  const [pivotL] = toOklab(back)
  const next = Math.min(1, Math.max(0, pivotL + (L - pivotL) * factor))
  // Fade chroma as lightness reaches black or white so the result stays inside sRGB.
  const room = Math.min(1, Math.min(next, 1 - next) / Math.max(1e-6, Math.min(L, 1 - L)))
  return toHex(fromOklab([next, a * room, b * room]))
}

/** Adjusted token values for the resolved palette; `read` returns a token's base value. */
export function contrastOverrides(
  read: (token: string) => string,
  percent: number,
): Record<string, string> {
  const factor = percent / 100
  const result: Record<string, string> = {}
  if (factor === 1) return result
  for (const [token, pivot] of contrastPivots) {
    const value = scaleContrast(read(`--yz-${token}`), read(`--yz-${pivot}`), factor)
    if (value) result[`--yz-${token}`] = value
  }
  return result
}

/** WCAG 2 contrast ratio of two hex colours. */
export function contrastRatio(front: string, back: string) {
  const luminance = (hex: string) =>
    parseHex(hex)!
      .map(toLinear)
      .reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0)
  const a = luminance(front),
    b = luminance(back)
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}
