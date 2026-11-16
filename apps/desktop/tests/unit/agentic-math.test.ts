import { describe, expect, it } from 'vitest'
import { normalizeMath, renderMarkdown } from '../../src/agent/markdown'

const backslash = String.fromCharCode(92)
const tex = (text: string) => text.replace(/\^\^/g, backslash)

describe('math typesetting', () => {
  it('renders inline and display TeX with KaTeX', () => {
    const html = renderMarkdown(tex('NDVI 为 $^^frac{NIR-R}{NIR+R}$\n\n$$^^sum_{i=1}^{n} x_i$$'))
    expect(html).toContain('class="katex"')
    expect(html).toContain('katex-display')
  })
  it('normalizes \\( \\) and \\[ \\] outside code only', () => {
    expect(normalizeMath(tex('a ^^(x^2^^) b'))).toBe('a $x^2$ b')
    expect(normalizeMath(tex('`^^(x^^)`'))).toBe(tex('`^^(x^^)`'))
    expect(normalizeMath(tex('^^[y^^]'))).toContain('$$y$$')
    expect(renderMarkdown(tex('^^(^^alpha^^)'))).toContain('class="katex"')
  })
  it('renders math fences and keeps invalid TeX harmless', () => {
    expect(renderMarkdown('```math\nE=mc^2\n```')).toContain('math-block')
    expect(renderMarkdown(tex('$^^frac{$'))).not.toContain('<script')
  })
})
