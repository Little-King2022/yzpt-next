/**
 * Live dictation with the local SenseVoice-Small service. Microphone audio is resampled to
 * mono PCM at the audio context rate, split into utterances by a simple energy gate, and re-decoded while the
 * utterance grows so partial text appears as the user speaks. Audio stays on this machine.
 */
import { api, unwrap } from '../api/client'

export interface DictationHandlers {
  /** Text committed so far plus the current partial hypothesis. */
  onText: (committed: string, partial: string) => void
  onError: (error: Error) => void
}

const RATE = 16000
const FRAME = 4096
const SILENCE_RMS = 0.006
const SILENCE_MS = 800
const PARTIAL_MS = 650
const MAX_SEGMENT_SECONDS = 25

function encode(samples: Float32Array) {
  const pcm = new Int16Array(samples.length)
  for (let i = 0; i < samples.length; i++)
    pcm[i] = Math.max(-1, Math.min(1, samples[i])) * 0x7fff
  const bytes = new Uint8Array(pcm.buffer)
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000)
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(binary)
}

export async function transcribe(samples: Float32Array, sampleRate = RATE) {
  return unwrap(
    await api().POST('/api/v1/asr/transcribe', {
      body: { pcm16_base64: encode(samples), sample_rate: sampleRate, language: 'auto' },
    }),
  ).text
}

/** Joins utterances; Chinese needs no separator, Latin text gets a space. */
export function joinText(left: string, right: string) {
  if (!left) return right
  if (!right) return left
  return /[A-Za-z0-9]$/.test(left) && /^[A-Za-z0-9]/.test(right) ? `${left} ${right}` : left + right
}

export class Dictation {
  private context?: AudioContext
  private stream?: MediaStream
  private node?: ScriptProcessorNode
  /** Live waveform tap for the recording oscilloscope. */
  analyser?: AnalyserNode
  private segment: Float32Array[] = []
  private committed = ''
  private partial = ''
  private heardSpeech = false
  private silentMs = 0
  private lastPartial = 0
  private partialPending = false
  private sampleRate = RATE
  private leading: Float32Array[] = []
  private busy: Promise<void> = Promise.resolve()
  private stopped = false

  constructor(private handlers: DictationHandlers) {}

  async start() {
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      })
      if (this.stopped) {
        this.stream.getTracks().forEach(track => track.stop())
        return
      }
      this.context = new AudioContext({ sampleRate: RATE })
      this.sampleRate = this.context.sampleRate
      if (this.sampleRate < 8000 || this.sampleRate > 48000) throw new Error('不支持当前麦克风采样率')
      const source = this.context.createMediaStreamSource(this.stream)
      this.analyser = this.context.createAnalyser()
      this.analyser.fftSize = 1024
      this.analyser.smoothingTimeConstant = 0.6
      source.connect(this.analyser)
      this.node = this.context.createScriptProcessor(FRAME, 1, 1)
      this.node.onaudioprocess = (event) => this.frame(event.inputBuffer.getChannelData(0))
      source.connect(this.node)
      this.node.connect(this.context.destination)
      if (this.context.state === 'suspended') await this.context.resume()
    } catch (error) {
      this.node?.disconnect()
      this.stream?.getTracks().forEach((track) => track.stop())
      if (this.context && this.context.state !== 'closed') await this.context.close()
      if (error instanceof DOMException && ['NotAllowedError', 'SecurityError'].includes(error.name))
        throw new Error('无法使用麦克风，请检查系统麦克风权限')
      if (error instanceof DOMException && ['NotFoundError', 'NotReadableError'].includes(error.name))
        throw new Error('无法使用麦克风，请检查设备连接')
      throw error
    }
  }

  private length() {
    return this.segment.reduce((total, part) => total + part.length, 0)
  }
  private samples() {
    const result = new Float32Array(this.length())
    let offset = 0
    for (const part of this.segment) {
      result.set(part, offset)
      offset += part.length
    }
    return result
  }
  private frame(input: Float32Array) {
    if (this.stopped) return
    const copy = new Float32Array(input)
    let energy = 0
    for (const value of copy) energy += value * value
    const rms = Math.sqrt(energy / copy.length)
    const ms = (copy.length / this.sampleRate) * 1000
    if (rms >= SILENCE_RMS) {
      this.heardSpeech = true
      this.silentMs = 0
    } else this.silentMs += ms
    if (!this.heardSpeech) {
      this.leading.push(copy)
      if (this.leading.length > 2) this.leading.shift()
      return
    }
    if (this.leading.length) {
      this.segment.push(...this.leading)
      this.leading = []
    }
    this.segment.push(copy)
    const seconds = this.length() / this.sampleRate
    const now = performance.now()
    if (this.silentMs >= SILENCE_MS || seconds >= MAX_SEGMENT_SECONDS) this.queue(true)
    else if (now - this.lastPartial >= PARTIAL_MS) {
      this.lastPartial = now
      this.queue(false)
    }
  }
  /** Decodes are serialized so partial and final results never arrive out of order. */
  private queue(final: boolean) {
    if (!final && this.partialPending) return
    const audio = this.samples()
    if (!final) this.partialPending = true
    if (final) {
      this.segment = []
      this.heardSpeech = false
      this.silentMs = 0
    }
    this.busy = this.busy.then(async () => {
      try {
        const text = audio.length / this.sampleRate >= 0.25 ? await transcribe(audio, this.sampleRate) : ''
        if (final) {
          this.committed = joinText(this.committed, text)
          this.partial = ''
        } else this.partial = text
        this.handlers.onText(this.committed, this.partial)
      } catch (error) {
        this.handlers.onError(error instanceof Error ? error : new Error(String(error)))
      } finally {
        if (!final) this.partialPending = false
      }
    })
  }
  /** Stops capture and resolves after the last utterance is decoded. */
  async stop() {
    if (this.stopped) return this.committed
    this.stopped = true
    this.node?.disconnect()
    this.analyser?.disconnect()
    this.stream?.getTracks().forEach((track) => track.stop())
    if (this.length()) this.queue(true)
    await this.busy
    await this.context?.close()
    return this.committed
  }
}
