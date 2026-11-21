<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { basicSetup } from 'codemirror'
import { HighlightStyle, indentUnit, syntaxHighlighting } from '@codemirror/language'
import { python } from '@codemirror/lang-python'
import { json } from '@codemirror/lang-json'
import { markdown } from '@codemirror/lang-markdown'
import { Compartment, EditorState, Transaction } from '@codemirror/state'
import { EditorView, keymap } from '@codemirror/view'
import { tags } from '@lezer/highlight'
import { codeEditorPhrases, t } from '../app/i18n'

const model = defineModel<string>({ required: true })
const props = withDefaults(defineProps<{
  label?: string
  language?: 'python' | 'json' | 'markdown' | 'text'
  readOnly?: boolean
  allowSaveShortcut?: boolean
}>(), { language: 'text' })
const emit = defineEmits<{ save: [] }>()
const element = ref<HTMLDivElement>()
const languageSlot = new Compartment()
const access = new Compartment()
const attributes = new Compartment()
const lineEnding = new Compartment()
let editor: EditorView | undefined

const styles = HighlightStyle.define([
  { tag: tags.keyword, color: 'var(--code-keyword)' },
  { tag: [tags.string, tags.regexp, tags.url], color: 'var(--code-string)' },
  { tag: [tags.number, tags.bool, tags.null], color: 'var(--code-number)' },
  { tag: [tags.comment, tags.meta], color: 'var(--yz-muted)' },
  { tag: [tags.heading, tags.strong], fontWeight: '700', color: 'var(--code-keyword)' },
  { tag: tags.emphasis, fontStyle: 'italic' },
  { tag: [tags.function(tags.variableName), tags.propertyName, tags.typeName], color: 'var(--code-name)' },
])
const languageConfig = () => {
  switch (props.language) {
    case 'python': return [python(), indentUnit.of('    ')]
    case 'json': return json()
    case 'markdown': return markdown()
    default: return []
  }
}
// Keep CRLF sources intact: CodeMirror then splits on and joins with the file's own separator.
const separatorOf = (text: string) => (text.includes('\r\n') ? '\r\n' : undefined)
const lineEndingConfig = (text: string) => {
  const separator = separatorOf(text)
  return separator ? EditorState.lineSeparator.of(separator) : []
}
const accessConfig = () => [EditorState.readOnly.of(props.readOnly), EditorView.editable.of(!props.readOnly)]
const contentAttributes = () => EditorView.contentAttributes.of({
  'aria-label': props.label || t('codeEditor'),
  spellcheck: 'false',
  autocorrect: 'off',
})

onMounted(() => {
  editor = new EditorView({
    parent: element.value,
    state: EditorState.create({
      doc: model.value,
      extensions: [
        basicSetup,
        syntaxHighlighting(styles),
        languageSlot.of(languageConfig()),
        lineEnding.of(lineEndingConfig(model.value)),
        access.of(accessConfig()),
        attributes.of(contentAttributes()),
        EditorState.phrases.of(codeEditorPhrases),
        EditorView.updateListener.of((update) => {
          if (!update.docChanged || update.transactions.some((transaction) => transaction.annotation(Transaction.userEvent) === 'model.sync')) return
          model.value = update.state.sliceDoc()
        }),
        keymap.of([{
          key: 'Mod-s',
          run: () => {
            if (!props.allowSaveShortcut) return false
            if (!props.readOnly) emit('save')
            return true
          },
        }]),
      ],
    }),
  })
})
watch(model, (value) => {
  if (!editor) return
  if (editor.state.facet(EditorState.lineSeparator) !== separatorOf(value))
    editor.dispatch({ effects: lineEnding.reconfigure(lineEndingConfig(value)) })
  const next = editor.state.toText(value)
  if (editor.state.doc.eq(next)) return
  editor.dispatch({
    changes: { from: 0, to: editor.state.doc.length, insert: next },
    annotations: [Transaction.addToHistory.of(false), Transaction.userEvent.of('model.sync')],
  })
})
watch(() => props.language, () => editor?.dispatch({ effects: languageSlot.reconfigure(languageConfig()) }))
watch(() => props.readOnly, () => editor?.dispatch({ effects: access.reconfigure(accessConfig()) }))
watch(() => props.label, () => editor?.dispatch({ effects: attributes.reconfigure(contentAttributes()) }))
onBeforeUnmount(() => editor?.destroy())
</script>

<template>
  <div ref="element" class="code-editor" :class="{ 'code-read-only': readOnly }" data-own-keys />
</template>

<style scoped>
.code-editor {
  --code-keyword: color-mix(in srgb, #a8558e 72%, var(--yz-text));
  --code-string: color-mix(in srgb, var(--yz-accent) 72%, var(--yz-text));
  --code-number: color-mix(in srgb, #b78235 70%, var(--yz-text));
  --code-name: color-mix(in srgb, #617ecd 72%, var(--yz-text));
  display: flex;
  flex-direction: column;
  width: 100%;
  min-width: 0;
  max-height: 360px;
  overflow: hidden;
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  color: var(--yz-text);
  background: var(--yz-panel);
}
.code-editor:focus-within { border-color: var(--yz-accent); }
.code-editor :deep(.cm-editor) {
  flex: 1;
  min-height: 0;
  outline: none;
  font-size: 12px;
}
.code-editor :deep(.cm-scroller) {
  overflow: auto;
  font-family: Consolas, 'Cascadia Mono', monospace;
  line-height: 1.65;
}
.code-editor :deep(.cm-content) { min-height: 68px; padding-block: 8px; }
.code-editor.code-read-only :deep(.cm-content) { min-height: 0; }
.code-editor :deep(.cm-line) { padding-inline: 9px; }
.code-editor :deep(.cm-gutters) {
  border-right: 1px solid var(--yz-border);
  color: var(--yz-muted);
  background: var(--yz-bg);
}
.code-editor :deep(.cm-activeLine),
.code-editor :deep(.cm-activeLineGutter) { background: var(--yz-accent-soft); }
.code-editor :deep(.cm-selectionBackground) { background: var(--yz-accent-soft) !important; }
.code-editor :deep(.cm-cursor) { border-left-color: var(--yz-text); }
.code-editor :deep(.cm-panels),
.code-editor :deep(.cm-tooltip),
.code-editor :deep(.cm-textfield),
.code-editor :deep(.cm-button) {
  color: var(--yz-text);
  background: var(--yz-bg);
  border-color: var(--yz-border);
}
</style>
