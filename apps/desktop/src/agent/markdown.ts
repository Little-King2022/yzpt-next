import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/core'
import python from 'highlight.js/lib/languages/python'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import powershell from 'highlight.js/lib/languages/powershell'
import bash from 'highlight.js/lib/languages/bash'

for (const [name, language] of Object.entries({ python, javascript, json, powershell, bash }))
  hljs.registerLanguage(name, language)

// Raw HTML and remote images never become active renderer content.
const markdown = new MarkdownIt({ html: false, linkify: true, breaks: true })
markdown.disable('image')
markdown.renderer.rules.fence = (tokens, index) => {
  const token = tokens[index]
  const language = token.info.trim().split(/\s+/)[0] || ''
  const source = token.content
  const highlighted =
    language && hljs.getLanguage(language) && source.length < 50000
      ? hljs.highlight(source, { language, ignoreIllegals: true }).value
      : markdown.utils.escapeHtml(source)
  return `<pre data-language="${markdown.utils.escapeHtml(language || 'text')}"><code>${highlighted}</code></pre>`
}
const defaultLink = markdown.renderer.rules.link_open
markdown.renderer.rules.link_open = (tokens, index, options, env, self) => {
  tokens[index].attrSet('target', '_blank')
  tokens[index].attrSet('rel', 'noopener noreferrer')
  return defaultLink
    ? defaultLink(tokens, index, options, env, self)
    : self.renderToken(tokens, index, options)
}

export function renderMarkdown(source: string) {
  return markdown.render(source)
}
