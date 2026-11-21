import { EditorState } from '@codemirror/state'
import { describe, expect, it } from 'vitest'

// CodeEditor.vue configures EditorState.lineSeparator from the draft and saves sliceDoc().
describe('code editor line endings', () => {
  it('round-trips CRLF drafts through edits', () => {
    const source = 'a = 1\r\nb = 2\r\n'
    const state = EditorState.create({ doc: source, extensions: EditorState.lineSeparator.of('\r\n') })
    expect(state.doc.lines).toBe(3)
    expect(state.sliceDoc()).toBe(source)
    const edited = state.update({ changes: { from: state.doc.line(2).to, insert: '\r\nc = 3' } }).state
    expect(edited.sliceDoc()).toBe('a = 1\r\nb = 2\r\nc = 3\r\n')
    expect(state.toText(source).eq(state.doc)).toBe(true)
  })

  it('keeps LF drafts unchanged without a configured separator', () => {
    const state = EditorState.create({ doc: 'x\ny\n' })
    expect(state.sliceDoc()).toBe('x\ny\n')
  })
})
