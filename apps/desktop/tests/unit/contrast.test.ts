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
const block = (selector: string) => {
  const start = css.indexOf(selector + ' {')
  expect(start, selector).toBeGreaterThanOrEqual(0)
  return tokens(css.slice(start, css.indexOf('}', start)))
}
const styles = {
  mineral: block(':root'),
  ink: block(":root[data-style='ink']"),
  graphite: block(":root[data-style='graphite']"),
}
function luminance(hex: string) {
  return [1, 3, 5]
    .map((index) => Number.parseInt(hex.slice(index, index + 2), 16) / 255)
    .map((value) => (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4))
    .reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0)
}
it.each(Object.entries(styles))('%s light text tokens meet 4.5:1 contrast', (_, light) => {
  for (const [front, back] of [
    ['text', 'panel'],
    ['muted', 'bg'],
    ['accent', 'panel'],
    ['accent', 'selected'],
    ['on-accent', 'accent'],
    ['on-primary', 'primary'],
    ['rail-text', 'rail'],
    ['rail-muted', 'rail'],
    ['rail-selected-text', 'rail-selected'],
    ['titlebar-text', 'titlebar'],
  ]) {
    expect(light[front], front).toBeDefined()
    const a = luminance(light[front]),
      b = luminance(light[back])
    expect(
      (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05),
      `${front}/${back}`,
    ).toBeGreaterThanOrEqual(4.5)
  }
})
