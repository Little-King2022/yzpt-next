import { ref } from 'vue'
import DOMPurify from 'dompurify'
import { renderMarkdown } from '../agent/markdown'
import { authorizedFetch } from '../api/client'
import { t } from '../app/i18n'

const RATE = 24000
const current = ref<string | null>(null)
let playback: { controller: AbortController; audio: AudioContext } | undefined

export function spokenText(markdown: string) {
  const body = DOMPurify.sanitize(renderMarkdown(markdown), {
    RETURN_DOM_FRAGMENT: true,
    USE_PROFILES: { html: true },
  })
  for (const node of body.querySelectorAll('pre, table, button, .katex-html')) node.remove()
  for (const node of body.querySelectorAll('p, li, br, h1, h2, h3, h4, blockquote')) node.append('\n')
  return body.textContent?.trim() || ''
}

export function speechSegments(text: string) {
  const parts: string[] = []
  let segment = '', units = 0
  for (const character of text) {
    segment += character
    units += /\p{Script=Han}/u.test(character) ? 2 : character.length
    if (units >= 9700 && (/[。！？.!?\n]/.test(character) || units >= 9900)) {
      parts.push(segment.trim())
      segment = ''
      units = 0
    }
  }
  if (segment.trim()) parts.push(segment.trim())
  return parts.filter(Boolean)
}

async function playAudio(audio: AudioContext, signal: AbortSignal, text: string) {
  let cursor = audio.currentTime
  let ended: Promise<void> | undefined
  const bufferSize = 9600
  const pending = new Uint8Array(bufferSize)
  for (const segment of speechSegments(text)) {
    const response = await authorizedFetch('/api/v1/agent/tts', {
      method: 'POST',
      body: JSON.stringify({ text: segment }),
      headers: { 'Content-Type': 'application/json' },
      signal,
    })
    if (!response.ok || !response.body) {
      const problem = await response.json().catch(() => null)
      throw new Error(problem?.title || t('ttsPlaybackFailed'))
    }
    const reader = response.body.getReader()
    let used = 0
    let received = 0

    function schedule(length: number) {
      if (length % 2) throw new Error(t('ttsPlaybackFailed'))
      const samples = new DataView(pending.buffer, 0, length)
      const buffer = audio.createBuffer(1, length / 2, RATE)
      const channel = buffer.getChannelData(0)
      for (let index = 0; index < channel.length; index++)
        channel[index] = samples.getInt16(index * 2, true) / 32768
      const source = audio.createBufferSource()
      source.buffer = buffer
      source.connect(audio.destination)
      cursor = Math.max(cursor, audio.currentTime + 0.025)
      source.start(cursor)
      cursor += buffer.duration
      ended = new Promise((resolve) => { source.onended = () => resolve() })
    }

    try {
      for (;;) {
        while (cursor - audio.currentTime > 8) {
          signal.throwIfAborted()
          await new Promise((resolve) => setTimeout(resolve, 100))
        }
        const { value, done } = await reader.read()
        if (done) break
        if (!value?.length) continue
        received += value.length
        for (let offset = 0; offset < value.length;) {
          const count = Math.min(bufferSize - used, value.length - offset)
          pending.set(value.subarray(offset, offset + count), used)
          used += count
          offset += count
          if (used === bufferSize) {
            schedule(used)
            used = 0
          }
        }
      }
      if (!received) throw new Error(t('ttsPlaybackFailed'))
      if (used) schedule(used)
    } catch (error) {
      if (signal.aborted) throw error
      throw new Error(t('ttsPlaybackFailed'), { cause: error })
    } finally {
      reader.releaseLock()
    }
  }
  if (ended) {
    let abort!: () => void
    try {
      await Promise.race([ended, new Promise<void>((resolve) => {
        abort = resolve
        if (signal.aborted) resolve()
        else signal.addEventListener('abort', abort, { once: true })
      })])
    } finally {
      signal.removeEventListener('abort', abort)
    }
  }
}

export function useReadAloud() {
  async function stop(runId: string) {
    if (current.value !== runId || !playback) return
    const playing = playback
    current.value = null
    playback = undefined
    playing.controller.abort()
    await playing.audio.close()
  }
  async function speak(runId: string, text: string) {
    if (current.value === runId) return stop(runId)
    const previous = playback
    const audio = new AudioContext()
    const controller = new AbortController()
    current.value = runId
    playback = { controller, audio }
    previous?.controller.abort()
    void previous?.audio.close().catch(() => undefined)
    try {
      await audio.resume()
      await playAudio(audio, controller.signal, text)
    } catch (error) {
      if (!controller.signal.aborted)
        throw error instanceof Error && error.message ? error : new Error(t('ttsPlaybackFailed'))
    } finally {
      if (playback?.controller === controller) {
        playback = undefined
        current.value = null
        controller.abort()
        await audio.close()
      }
    }
  }
  return { current, speak, stop }
}
