import type { Block } from './agui'

export interface WebSource {
  url: string
  origin: string
  iconUrl: string
  site: string
  title: string
  snippet: string
  publishedAt: string
}

export function webUrl(value: unknown): URL | undefined {
  if (typeof value !== 'string' || value.length > 4096) return
  try {
    const url = new URL(value)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return
    url.hash = ''
    return url
  } catch {
    return
  }
}

export function webSources(blocks: Block[]): WebSource[] {
  const sources = new Map<string, WebSource>()
  for (const block of blocks) {
    if (block.kind !== 'tool' || !block.result ||
        !['search_web', 'read_web_page'].includes(block.name)) continue
    let output
    try { output = JSON.parse(block.result) } catch { continue }
    const rows = Array.isArray(output?.results) ? output.results : [output]
    for (const item of rows) {
      const url = webUrl(item?.url)
      if (!url) continue
      const previous = sources.get(url.href)
      const site = url.hostname.replace(/^www\./, '')
      const title = typeof item.title === 'string' ? item.title.trim() : ''
      const snippet = typeof item.snippet === 'string' ? item.snippet.trim()
        : typeof item.text === 'string' ? item.text.replace(/\s+/g, ' ').trim().slice(0, 320) : ''
      const icon = webUrl(item.icon_url)?.href
      sources.set(url.href, {
        url: url.href,
        origin: url.origin,
        iconUrl: icon || previous?.iconUrl || url.origin + '/favicon.ico',
        site,
        title: title || previous?.title || site,
        snippet: previous?.snippet || snippet,
        publishedAt: previous?.publishedAt || (typeof item.published_at === 'string' ? item.published_at : ''),
      })
    }
  }
  return [...sources.values()]
}
