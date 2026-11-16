import { describe, expect, it } from 'vitest'
import { renderMarkdown } from '../../src/agent/markdown'

describe('Agent markdown', () => {
  it('renders headings, lists, tables and highlighted native code', () => {
    const html = renderMarkdown(
      '## 检查结果\n\n**波段**\n\n- RGB\n\n| 数据 | 数量 |\n| --- | --- |\n| 影像 | 2 |\n\n```python\nprint("中文")\n```',
    )
    expect(html).toContain('<h2>检查结果</h2>')
    expect(html).toContain('<strong>波段</strong>')
    expect(html).toContain('<table>')
    expect(html).toContain('hljs-string')
  })
  it('keeps provider HTML inert and blocks executable links and image requests', () => {
    const html = renderMarkdown(
      '<img src=x onerror=alert(1)>\n\n[x](javascript:alert(1))\n\n![remote](https://invalid.test/tracker.png)\n\n```unknown\n<script>alert(1)</script>\n```',
    )
    expect(html).not.toMatch(/<(img|script)/)
    expect(html).not.toContain('href="javascript:')
    expect(html).toContain('&lt;script&gt;')
  })
  it('handles unfinished streamed fences and safe links', () => {
    const html = renderMarkdown('[证据](https://example.com)\n\n```python\nprint(')
    expect(html).toContain('rel="noopener noreferrer"')
    expect(html).toContain('<pre data-language="python">')
    expect(html).toContain('</code></pre>')
  })
})
