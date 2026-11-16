<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import DOMPurify from 'dompurify'
import { renderMarkdown } from '../markdown'
import { t } from '../../app/i18n'
const props = withDefaults(defineProps<{ text: string; copyable?: boolean }>(), { copyable: true })
const rendered = ref('')
let frame = 0
// Coalesce token bursts; completed messages retain stable DOM while another message streams.
watch(
  () => props.text,
  () => {
    if (!frame)
      frame = requestAnimationFrame(() => {
        rendered.value = DOMPurify.sanitize(renderMarkdown(props.text), {
          USE_PROFILES: { html: true, mathMl: true, svg: true },
          ADD_ATTR: ['target'],
          FORBID_TAGS: ['img', 'style'],
        })
        frame = 0
      })
  },
  { immediate: true },
)
onBeforeUnmount(() => cancelAnimationFrame(frame))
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
  const url = link.getAttribute('href') || ''
  if (/^https?:\/\//i.test(url)) void window.yzpt.shell.openExternal(url)
}
</script>
<template>
  <div class="markdown-response">
    <div class="message-text markdown-body" @click="openLink" v-html="rendered" />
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
  position: relative;
  padding: 42px 18px 16px;
  margin: 1em 0;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  overflow: auto;
  max-height: 420px;
  background: var(--yz-subtle);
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
  top: 6px;
  right: 6px;
  border: 0;
  border-radius: var(--yz-radius);
  padding: 2px 8px;
  font: inherit;
  font-size: 11px;
  color: var(--yz-muted);
  background: var(--yz-panel);
  cursor: pointer;
  opacity: 0;
  transition: opacity 120ms;
}
.markdown-body pre:hover .code-copy,
.markdown-body .code-copy:focus-visible {
  opacity: 1;
}
</style>
