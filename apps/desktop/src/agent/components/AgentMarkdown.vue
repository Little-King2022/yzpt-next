<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import DOMPurify from 'dompurify'
import { renderMarkdown } from '../markdown'
import { renderDiagram } from '../mermaid'
import { format, t } from '../../app/i18n'
import { motionIsReduced, onMotionChange } from '../../app/motion'
import { webUrl, type WebSource } from '../../agentic/webSources'
const props = withDefaults(
  defineProps<{
    text: string
    copyable?: boolean
    streaming?: boolean
    revealOnMount?: boolean
    sources?: WebSource[]
  }>(),
  { copyable: true, streaming: false },
)
const emit = defineEmits<{ citation: [number] }>()
const sourceNumbers = computed(() => new Map(props.sources?.map((item, index) => [item.url, index + 1])))
const bodyRef = ref<HTMLElement | null>(null)

/*
 * Streaming reveal. Network chunks arrive in bursts; the text is paced out at an adaptive rate
 * and every newly shown run fades in. Each run remembers when it appeared, so when the last
 * block is re-rendered the run is re-wrapped with a negative animation delay and its fade
 * continues instead of restarting or snapping to full opacity.
 */
const FADE_MS = 420
const TICK_MS = 40
type Run = { from: number; to: number; at: number }

const revealing = ref(false)
let frame = 0
let lastTick = 0
let carry = 0
let shown = 0
let revealed = ''
let renderedLength = 0
let runs: Run[] = []
let diagramRevision = 0
let stopWatchingMotion: (() => void) | undefined
const diagramUrls = new Set<string>()

function clearDiagrams() {
  diagramRevision++
  for (const url of diagramUrls) URL.revokeObjectURL(url)
  diagramUrls.clear()
  bodyRef.value?.querySelectorAll('.mermaid-render').forEach((node) => node.remove())
}
function renderDiagrams() {
  const revision = diagramRevision
  for (const code of bodyRef.value?.querySelectorAll('pre[data-language="mermaid" i] > code') ?? []) {
    const current = () => diagramRevision === revision && code.isConnected
    void renderDiagram(code.textContent ?? '', current).then((svg) => {
      if (!svg || !current()) return
      const image = document.createElement('img')
      const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }))
      diagramUrls.add(url)
      image.className = 'mermaid-render'
      image.alt = t('mermaidDiagram')
      image.src = url
      code.parentElement?.before(image)
    }).catch(() => {
      if (!current()) return
      const error = document.createElement('p')
      error.className = 'mermaid-render mermaid-error'
      error.textContent = t('mermaidInvalid')
      code.parentElement?.before(error)
    })
  }
}

function sanitize(raw: string): string {
  return DOMPurify.sanitize(renderMarkdown(raw), {
    USE_PROFILES: { html: true, mathMl: true, svg: true },
    ADD_ATTR: ['target'],
    FORBID_TAGS: ['img', 'style'],
  })
}

/** Wrap rendered-text offsets [from, to) in fade spans that are already `age` ms into the fade. */
function wrapRun(root: Node, from: number, to: number, age: number) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  const hits: [Text, number, number][] = []
  let offset = 0
  for (let node = walker.nextNode() as Text | null; node && offset < to; node = walker.nextNode() as Text | null) {
    const end = offset + node.length
    if (end > from && node.data.trim() && !node.parentElement?.closest('math, svg')) {
      hits.push([node, Math.max(from, offset) - offset, Math.min(to, end) - offset])
    }
    offset = end
  }
  for (const [node, start, stop] of hits) {
    const target = start > 0 ? node.splitText(start) : node
    if (stop - start < target.length) target.splitText(stop - start)
    const span = document.createElement('span')
    span.className = 'stream-fresh'
    span.style.animationDelay = `${-Math.round(age)}ms`
    target.replaceWith(span)
    span.appendChild(target)
  }
}

/** Keep the unchanged leading blocks (selection, layout) and replace only what differs. */
function patch(container: HTMLElement, next: DocumentFragment) {
  const nextChildren = Array.from(next.childNodes)
  const prevChildren = Array.from(container.childNodes)
  let same = 0
  while (
    same < prevChildren.length &&
    same < nextChildren.length &&
    prevChildren[same].isEqualNode(nextChildren[same])
  ) {
    same++
  }
  for (const node of prevChildren.slice(same)) node.remove()
  container.append(...nextChildren.slice(same))
}

function render(source: string, animate: boolean) {
  const container = bodyRef.value
  if (!container) return
  const tpl = document.createElement('template')
  tpl.innerHTML = sanitize(source)
  for (const link of tpl.content.querySelectorAll('a[href]')) {
    const number = sourceNumbers.value.get(webUrl(link.getAttribute('href'))?.href ?? '')
    if (!number) continue
    link.classList.add('web-inline-citation')
    link.setAttribute('data-citation', String(number))
    link.setAttribute('title', props.sources?.[number - 1]?.title ?? '')
    link.setAttribute('aria-label', format('webCitation', number))
    link.textContent = String(number)
  }
  const length = tpl.content.textContent?.length ?? 0
  const now = performance.now()
  if (animate && length > renderedLength) runs.push({ from: renderedLength, to: length, at: now })
  runs = animate ? runs.filter((run) => now - run.at < FADE_MS) : []
  for (const run of runs) wrapRun(tpl.content, Math.min(run.from, length), Math.min(run.to, length), now - run.at)
  renderedLength = length
  patch(container, tpl.content)
}

/** Don't stop inside a Latin word; finish it if it ends soon. */
function wordEnd(text: string, end: number) {
  const word = /[A-Za-z0-9_]/
  let next = end
  while (next < text.length && next - end < 16 && word.test(text[next - 1] || '') && word.test(text[next])) next++
  return next
}

function showAll() {
  cancelAnimationFrame(frame)
  frame = 0
  revealing.value = false
  shown = props.text.length
  revealed = props.text
  clearDiagrams()
  render(revealed, false)
  if (!props.streaming) renderDiagrams()
}

function tick(now: number) {
  frame = 0
  const full = props.text
  if (!full.startsWith(revealed)) {
    shown = 0
    revealed = ''
    renderedLength = 0
    runs = []
    if (bodyRef.value) bodyRef.value.textContent = ''
  }
  const backlog = full.length - shown
  if (backlog > 0 && now - lastTick >= TICK_MS) {
    // Drain any backlog within ~0.4 s while streaming (faster once the answer is complete),
    // but never slower than a comfortable reading pace.
    const rate = props.streaming ? Math.max(48, backlog / 0.4) : Math.max(160, backlog / 0.25)
    carry += (rate * Math.min(now - lastTick, 120)) / 1000
    const step = Math.floor(carry)
    if (step > 0) {
      carry -= step
      shown = wordEnd(full, Math.min(full.length, shown + step))
      revealed = full.slice(0, shown)
      render(revealed, true)
    }
    lastTick = now
  }
  const fading = runs.some((run) => now - run.at < FADE_MS)
  if (shown < full.length || fading) frame = requestAnimationFrame(tick)
  else if (!props.streaming) showAll()
}

function reveal() {
  if (motionIsReduced()) return showAll()
  if (!revealing.value) clearDiagrams()
  revealing.value = true
  if (frame) return
  lastTick = performance.now() - TICK_MS
  frame = requestAnimationFrame(tick)
}

onMounted(() => {
  if (props.streaming || props.revealOnMount) reveal()
  else showAll()
  stopWatchingMotion = onMotionChange((reduced) => {
    if (reduced && revealing.value) showAll()
    else if (!reduced && props.streaming) reveal()
  })
})
watch(
  () => [props.text, props.streaming, sourceNumbers.value] as const,
  () => (props.streaming || revealing.value ? reveal() : showAll()),
)
onBeforeUnmount(() => {
  stopWatchingMotion?.()
  cancelAnimationFrame(frame)
  clearDiagrams()
})
const copied = ref(false)
const copyLabel = computed(() => t(copied.value ? 'agentCopied' : 'agentCopyAnswer'))
async function copy() {
  try {
    await navigator.clipboard.writeText(props.text)
    copied.value = true
  } catch {
    copied.value = false
  }
}
function openLink(event: MouseEvent) {
  const button = event.target instanceof Element ? event.target.closest('.code-copy') : null
  if (button) {
    const code = button.parentElement?.querySelector('code')?.textContent || ''
    void navigator.clipboard.writeText(code).then(() => {
      button.textContent = t('copied')
      setTimeout(() => (button.textContent = t('copy')), 1400)
    })
    return
  }
  const link = event.target instanceof Element ? event.target.closest('a') : null
  if (!link) return
  event.preventDefault()
  const citation = link.getAttribute('data-citation')
  if (citation) {
    emit('citation', Number(citation))
    return
  }
  const url = link.getAttribute('href') || ''
  if (/^https?:\/\//i.test(url)) void window.yzpt.shell.openExternal(url)
}
</script>
<template>
  <div class="markdown-response" :class="{ revealing }">
    <div ref="bodyRef" class="message-text markdown-body" @click="openLink" />
    <button
      v-if="copyable"
      class="agent-text-action copy-answer"
      :aria-label="copyLabel"
      @click="copy"
    >
      {{ copyLabel }}
    </button>
  </div>
</template>
<style>
.markdown-body {
  font-size: 14px;
  line-height: 1.85;
  overflow-wrap: anywhere;
  user-select: text;
}
.markdown-body > :first-child {
  margin-top: 0;
}
.markdown-body > :last-child {
  margin-bottom: 0;
}
.markdown-body img.mermaid-render {
  display: block;
  max-width: 100%;
  height: auto;
  margin: 1em auto;
  border-radius: var(--yz-radius);
  background: white;
}
.markdown-body .mermaid-error {
  color: var(--yz-muted);
  font-size: 12px;
}
.markdown-body p {
  margin: 0.7em 0;
}
.markdown-body h1,
.markdown-body h2,
.markdown-body h3,
.markdown-body h4 {
  line-height: 1.45;
  margin: 1.55em 0 0.65em;
  letter-spacing: -0.025em;
  font-weight: 600;
}
.markdown-body h1 {
  font-size: 1.6em;
}
.markdown-body h2 {
  font-size: 1.3em;
}
.markdown-body h3 {
  font-size: 1.1em;
}
.markdown-body ul,
.markdown-body ol {
  padding-left: 1.5em;
  margin: 0.65em 0;
}
.markdown-body li {
  padding-left: 0.2em;
  margin: 0.3em 0;
}
.markdown-body li::marker {
  color: var(--yz-faint);
}
.markdown-body strong {
  font-weight: 650;
}
.markdown-body a {
  color: var(--yz-accent);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.markdown-body .web-inline-citation {
  display: inline-grid;
  place-items: center;
  min-width: 1.45em;
  height: 1.45em;
  box-sizing: border-box;
  padding-inline: 0.2em;
  margin-inline: 0.22em;
  vertical-align: 0.23em;
  font-size: 0.72em;
  line-height: 1;
  font-weight: 600;
  color: var(--yz-muted);
  text-decoration: none;
  background: var(--yz-hover);
  border: 1px solid var(--yz-border);
  border-radius: 5px;
}
.markdown-body .web-inline-citation:hover { color: var(--yz-accent); border-color: var(--yz-accent); }
.markdown-body blockquote {
  margin: 1em 0;
  padding: 0.25em 1em;
  border-left: 3px solid var(--yz-accent);
  background: var(--yz-subtle);
  color: var(--yz-muted);
  border-radius: 0 8px 8px 0;
}
.markdown-body code {
  font-family: var(--yz-mono);
  font-size: 0.88em;
  background: var(--yz-hover);
  padding: 0.14em 0.4em;
  border-radius: var(--yz-radius-sm);
}
.markdown-body pre {
  position: relative;
  padding: 40px 18px 16px;
  margin: 1em 0;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  overflow: auto;
  max-height: 420px;
  background: var(--yz-subtle);
  box-shadow: var(--yz-shadow-sm);
  line-height: 1.65;
}
.markdown-body pre::before {
  content: attr(data-language);
  position: absolute;
  top: 10px;
  left: 18px;
  color: var(--yz-muted);
  font: 11px var(--yz-mono);
}
.markdown-body pre code {
  padding: 0;
  background: transparent;
  font-size: 12px;
  white-space: pre;
}
.markdown-body table {
  display: block;
  width: max-content;
  max-width: 100%;
  overflow-x: auto;
  border-collapse: collapse;
  margin: 1em 0;
  font-size: 12px;
}
.markdown-body th,
.markdown-body td {
  padding: 9px 14px;
  border-bottom: 1px solid var(--yz-border);
  text-align: left;
  min-width: 80px;
}
.markdown-body th {
  background: var(--yz-subtle);
  font-weight: 600;
}
.markdown-body hr {
  border: 0;
  border-top: 1px solid var(--yz-border);
  margin: 1.5em 0;
}
.markdown-body .hljs-keyword,
.markdown-body .hljs-literal {
  color: var(--yz-info);
}
.markdown-body .hljs-string,
.markdown-body .hljs-title {
  color: var(--yz-accent);
}
.markdown-body .hljs-number,
.markdown-body .hljs-attr {
  color: var(--yz-warning);
}
.markdown-body .hljs-comment {
  color: var(--yz-muted);
  font-style: italic;
}
.copy-answer {
  margin-top: 12px;
  opacity: 0.65;
  font-size: 11px !important;
}
.markdown-response:hover .copy-answer,
.copy-answer:focus-visible {
  opacity: 1;
}
.markdown-body .code-copy {
  position: absolute;
  top: 7px;
  right: 8px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  padding: 2px 8px;
  font: inherit;
  font-size: 11px;
  color: var(--yz-muted);
  background: var(--yz-panel);
  cursor: pointer;
  opacity: 0;
  transition:
    opacity 140ms var(--yz-ease),
    background 140ms var(--yz-ease),
    color 140ms var(--yz-ease);
}
.markdown-body .code-copy:hover {
  background: var(--yz-hover);
  color: var(--yz-text);
}
.markdown-body pre:hover .code-copy,
.markdown-body .code-copy:focus-visible {
  opacity: 1;
}
.markdown-body .stream-fresh {
  animation: stream-fresh-in 420ms cubic-bezier(0.25, 0.1, 0.25, 1) both;
}
@keyframes stream-fresh-in {
  from {
    opacity: 0;
    filter: blur(1.5px);
  }
  to {
    opacity: 1;
    filter: none;
  }
}
</style>
