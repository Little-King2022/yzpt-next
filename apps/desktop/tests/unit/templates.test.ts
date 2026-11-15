// SPDX-License-Identifier: AGPL-3.0-only
import { readFileSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse, compileTemplate } from 'vue/compiler-sfc'
import { expect, it } from 'vitest'
function vueFiles(root: string): string[] {
  return readdirSync(root, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory()
      ? vueFiles(resolve(root, entry.name))
      : entry.name.endsWith('.vue')
        ? [resolve(root, entry.name)]
        : [],
  )
}
it.each(vueFiles(resolve('src')))('parses Vue template %s', (filename) => {
  const { descriptor, errors } = parse(readFileSync(filename, 'utf8'), { filename })
  expect(errors).toEqual([])
  if (descriptor.template)
    expect(
      compileTemplate({ source: descriptor.template.content, filename, id: filename }).errors,
    ).toEqual([])
})
