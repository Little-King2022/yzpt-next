import { nextTick, onScopeDispose, ref, shallowRef, watch, type Ref } from 'vue'
import { useSpeechModel } from '../stores/speech'
import { useSettingsDialog } from '../stores/settings'
import { useWorkbench } from '../stores/workbench'
import { showErrorToast } from '../ui/errorToast'
import { Dictation, joinText } from './speech'

/** One capture session per composer, inserting live transcription at its selection. */
export function useDictation(input: Ref<HTMLTextAreaElement | undefined>, draft: Ref<string>) {
  const model = useSpeechModel(), workbench = useWorkbench()
  const dictation = shallowRef<Dictation | null>(null)
  const finishing = ref(false)
  let starting: Dictation | null = null
  let generation = 0
  function cancel() {
    generation++
    const session = dictation.value ?? starting
    starting = null
    dictation.value = null
    finishing.value = false
    if (session) void workbench.perform(() => session.stop())
  }
  onScopeDispose(cancel)
  const settings = useSettingsDialog()
  watch(() => settings.open, open => { if (open) cancel() })
  async function toggleVoice() {
    if (finishing.value) return
    const id = ++generation
    finishing.value = true
    try {
      if (dictation.value) {
        // Allow the last transcription to land before unlocking the draft.
        try {
          await dictation.value.stop()
        } finally {
          if (id === generation) {
            dictation.value = null
            input.value?.focus({ preventScroll: true })
          }
        }
        return
      }
      if (!await model.readyForInput(() => id === generation) || generation !== id) return
      const caret = input.value?.selectionStart ?? draft.value.length
      const before = draft.value.slice(0, caret), after = draft.value.slice(input.value?.selectionEnd ?? caret)
      const session = new Dictation({
        onText: (committed, partial) => {
          if (dictation.value !== session) return
          const prefix = before + joinText(committed, partial)
          draft.value = prefix + after
          void nextTick(() => {
            if (dictation.value === session) input.value?.setSelectionRange(prefix.length, prefix.length)
          })
        },
        onError: error => {
          if (dictation.value !== session) return
          cancel()
          showErrorToast(error.message)
        },
      })
      starting = session
      try {
        await session.start()
        if (generation === id) dictation.value = session
      } catch (error) {
        if (generation === id) throw error
      } finally {
        if (starting === session) starting = null
      }
    } finally {
      if (id === generation) finishing.value = false
    }
  }
  return { dictation, finishing, toggleVoice, cancel }
}
