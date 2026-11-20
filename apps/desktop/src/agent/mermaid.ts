import DOMPurify from 'dompurify'

let queue = Promise.resolve()
let nextId = 0

export function renderDiagram(source: string, isCurrent: () => boolean) {
  const result = queue.then(async () => {
    if (!isCurrent()) return
    if (source.length > 20_000 || /^\s*---\s*\r?\n/.test(source) ||
        /%%\s*\{|<\s*(?:img|image)\b|@\s*\{[^}]*\bimg\s*:/i.test(source))
      throw new Error('Unsupported Mermaid configuration')
    const { default: mermaid } = await import('mermaid')
    if (!isCurrent()) return
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: 'strict',
      htmlLabels: false,
      suppressErrorRendering: true,
      maxTextSize: 20_000,
      maxEdges: 250,
    })
    const { svg } = await mermaid.render(`yzpt-diagram-${nextId++}`, source)
    if (!isCurrent()) return
    return DOMPurify.sanitize(svg, {
      USE_PROFILES: { svg: true, svgFilters: true },
      FORBID_TAGS: ['a', 'image', 'foreignObject'],
      FORBID_ATTR: ['href', 'xlink:href'],
    })
  })
  queue = result.then(() => {}, () => {})
  return result
}
