import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/core'
import python from 'highlight.js/lib/languages/python'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import powershell from 'highlight.js/lib/languages/powershell'
import bash from 'highlight.js/lib/languages/bash'
import katex from 'katex'
import markdownItKatex from '@vscode/markdown-it-katex'
import 'katex/dist/katex.min.css'
import { t } from '../app/i18n'

for (const [name, language] of Object.entries({ python, javascript, json, powershell, bash }))
  hljs.registerLanguage(name, language)

// Raw HTML and remote images never become active renderer content.
const markdown = new MarkdownIt({ html: false, linkify: true, breaks: true })
markdown.disable('image')
// KaTeX typesets $…$ and $$…$$; invalid TeX renders as an inline error, never throws.
// The plugin is CommonJS with `exports.default`; bundlers may hand back the module namespace.
const katexPlugin =
  (markdownItKatex as unknown as { default?: typeof markdownItKatex }).default ?? markdownItKatex
markdown.use(katexPlugin, { throwOnError: false })
const MATH_FENCES = new Set(['math', 'latex', 'tex'])
markdown.renderer.rules.fence = (tokens, index) => {
  const token = tokens[index]
  const language = token.info.trim().split(/\s+/)[0] || ''
  const source = token.content
  if (MATH_FENCES.has(language))
    return `<div class="math-block">${katex.renderToString(source, { displayMode: true, throwOnError: false })}</div>`
  const highlighted =
    language && hljs.getLanguage(language) && source.length < 50000
      ? hljs.highlight(source, { language, ignoreIllegals: true }).value
      : markdown.utils.escapeHtml(source)
  const label = markdown.utils.escapeHtml(language || 'text')
  return `<pre data-language="${label}"><button type="button" class="code-copy">${t('copy')}</button><code>${highlighted}</code></pre>`
}
const defaultLink = markdown.renderer.rules.link_open
markdown.renderer.rules.link_open = (tokens, index, options, env, self) => {
  tokens[index].attrSet('target', '_blank')
  tokens[index].attrSet('rel', 'noopener noreferrer')
  return defaultLink
    ? defaultLink(tokens, index, options, env, self)
    : self.renderToken(tokens, index, options)
}

const CODE = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g
const DISPLAY = /\\\[([\s\S]+?)\\\]/g
const INLINE = /\\\(([\s\S]+?)\\\)/g

/** Models often write LaTeX as \( … \) and \[ … \]; normalize outside code spans. */
export function normalizeMath(source: string) {
  return source
    .split(CODE)
    .map((part, index) =>
      index % 2
        ? part
        : part
            .replace(DISPLAY, (_, body: string) => `\n$$${body}$$\n`)
            .replace(INLINE, (_, body: string) => `$${body.trim()}$`),
    )
    .join('')
}

export function renderMarkdown(source: string) {
  return markdown.render(normalizeMath(source))
}
