import DOMPurify from 'dompurify'

let queue = Promise.resolve()
let nextId = 0

const flowchartHeader = /^(?:flowchart|graph)\b/i
const adjacentBranches =
  /^([ \t]*[A-Za-z_]\w*[ \t]*--+>[ \t]*(?:\|[^|\r\n]*\|[ \t]*)?[A-Za-z_]\w*)[ \t]+(?=([A-Za-z_]\w*)[ \t]*--+>)/

function repairBranchSeparator(source: string, error: unknown): string | undefined {
  const diagram = source.trimStart()
  if (!flowchartHeader.test(diagram)) return
  const hash = (error as { hash?: { token?: string; text?: string; loc?: { first_line: number } } } | null)?.hash
  if (hash?.token !== 'NODE_STRING' || !hash.loc) return

  const lines = diagram.split(/\r\n?|\n/)
  const index = hash.loc.first_line - 1
  const line = lines[index]
  const match = line?.match(adjacentBranches)
  if (!match || match[2] !== hash.text) return

  // The parser found a new edge after an already complete edge. Insert its missing separator.
  lines[index] = `${match[1]}\n${line.slice(match[0].length)}`
  return lines.join('\n')
}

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
      // The SVG is an image resource, so give it intrinsic dimensions for the responsive image.
      flowchart: { useMaxWidth: false },
      maxTextSize: 20_000,
      maxEdges: 250,
    })
    const id = `yzpt-diagram-${nextId++}`
    const { svg } = await mermaid.render(id, source).catch((error: unknown) => {
      const repaired = repairBranchSeparator(source, error)
      if (!repaired || !isCurrent()) throw error
      return mermaid.render(id, repaired)
    })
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
