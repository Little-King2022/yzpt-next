import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { confirmAction } from '../app/confirm'
import { format, t } from '../app/i18n'
import { useSettingsDialog } from './settings'

export const useSpeechModel = defineStore('speechModel', () => {
  const status = ref<components['schemas']['AsrStatus']>()
  const pending = ref(false)
  const installing = computed(() => status.value?.state === 'downloading' || status.value?.state === 'verifying')
  let revision = 0
  async function refresh() {
    const request = ++revision
    const result = unwrap(await api().GET('/api/v1/asr/status'))
    if (request === revision) status.value = result
    return result
  }
  async function change(remove: boolean) {
    if (pending.value) return
    pending.value = true
    try {
      const result = remove ? await api().DELETE('/api/v1/asr/model') : await api().POST('/api/v1/asr/model')
      ++revision
      status.value = unwrap(result)
    } finally { pending.value = false }
  }
  async function remove() {
    const external = status.value?.source !== 'managed'
    try {
      await confirmAction(format(external ? 'speechDisableConfirm' : 'speechRemoveConfirm', 'SenseVoice-Small'), '', {
        confirmButtonText: t(external ? 'invalidate' : 'remove'), danger: !external,
      })
    } catch { return }
    await change(true)
  }
  async function readyForInput(stillOpen: () => boolean) {
    const current = await refresh()
    if (!stillOpen()) return false
    if (current.available) return true
    const settings = useSettingsDialog()
    if (current.state === 'installed') throw new Error(current.reason || t('speechUnavailable'))
    if (!installing.value) {
      const restore = current.state === 'disabled'
      try {
        await confirmAction(t(restore ? 'speechRestorePrompt' : 'speechDownloadPrompt'), t('voiceInput'), {
          confirmButtonText: t(restore ? 'restore' : 'speechDownload'), type: 'info',
        })
      } catch { return false }
      settings.show('speech')
      await change(false)
    } else settings.show('speech')
    return false
  }
  return { status, installing, pending, refresh, install: () => change(false), remove, readyForInput }
})
