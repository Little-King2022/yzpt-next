// SPDX-License-Identifier: AGPL-3.0-only
import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
const css = readFileSync('src/app/style.css', 'utf8')
const tokens = (block: string) =>
  Object.fromEntries(
    [...block.matchAll(/--yz-([\w-]+):\s*(#[\da-f]{3,6})/g)].map((match) => [
      match[1],
      match[2].length === 4
        ? '#' +
          match[2]
            .slice(1)
            .split('')
            .map((c) => c + c)
            .join('')
        : match[2],
    ]),
  )
const light = tokens(css.match(/:root\s*\{([^}]+)\}/)![1])
const dark = {
  ...light,
  ...tokens(css.match(/:root\[data-theme=['"]?dark['"]?\]\s*\{([^}]+)\}/)![1]),
}
function luminance(hex: string) {
  return [1, 3, 5]
    .map((index) => Number.parseInt(hex.slice(index, index + 2), 16) / 255)
    .map((value) => (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4))
    .reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0)
}
for (const [name, colors] of [
  ['light', light],
  ['dark', dark],
] as const) {
  it(`${name} text tokens meet 4.5:1 contrast`, () => {
    for (const [front, back] of [
      ['text', 'panel'],
      ['muted', 'bg'],
      ['accent', 'panel'],
      ['accent', 'selected'],
      ['on-accent', 'accent'],
    ]) {
      const a = luminance(colors[front]),
        b = luminance(colors[back])
      expect(
        (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05),
        `${front}/${back}`,
      ).toBeGreaterThanOrEqual(4.5)
    }
  })
}
