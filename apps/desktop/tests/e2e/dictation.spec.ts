import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { existsSync } from 'node:fs'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { homedir, tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

const config = process.env.YZPT_CONFIG || (process.platform === 'darwin'
  ? join(homedir(), 'Library/Application Support/YZPT')
  : join(process.env.APPDATA || join(homedir(), '.config'), 'YZPT'))
const model = process.env.YZPT_ASR_MODEL_DIR || join(config, 'models/asr/sense-voice-small')

test('transcribes microphone speech into the selected text', async () => {
  test.skip(!existsSync(join(model, 'model.int8.onnx')), '本地语音模型未安装')
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-dictation-'))
  const app = await electron.launch({
    args: [resolve('.'), '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
      `--use-file-for-fake-audio-capture=${resolve('../../backend/tests/asr-zh.wav')}`],
    env: { ...process.env, ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: directory, YZPT_ASR_MODEL_DIR: model },
  })
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    const { baseUrl, token } = await page.evaluate(() => window.yzpt.backend())
    const response = await fetch(`${baseUrl}/api/v1/agent/profiles`, {
      method: 'PUT', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ active_profile_id: 'fixture', profiles: [{ id: 'fixture', name: 'Fixture',
        base_url: 'http://127.0.0.1:19999/v1', selected_model_id: 'fixture-model',
        models: [{ model_id: 'fixture-model' }] }] }),
    })
    expect(response.ok).toBe(true)
    const clip = (await readFile(resolve('../../backend/tests/asr-zh.wav'))).toString('base64')
    await page.addInitScript((base64) => {
      navigator.mediaDevices.getUserMedia = async () => {
        const context = new AudioContext()
        const bytes = Uint8Array.from(atob(base64), (character) => character.charCodeAt(0))
        const audio = await context.decodeAudioData(bytes.buffer)
        const source = context.createBufferSource()
        const target = context.createMediaStreamDestination()
        source.buffer = audio
        source.loop = true
        source.connect(target)
        source.start()
        target.stream.getAudioTracks()[0].addEventListener('ended', () => { void context.close() })
        return target.stream
      }
    }, clip)
    await page.reload()
    const input = page.getByRole('textbox', { name: '任务目标' })
    const mic = page.getByRole('button', { name: '语音输入', exact: true })
    await expect(mic).toBeEnabled()
    await input.fill('前替换后')
    await input.evaluate((element: HTMLTextAreaElement) => element.setSelectionRange(1, 3))
    await mic.click()
    await expect(input).toHaveAttribute('readonly', '')
    await expect(input).toHaveValue(/早上/, { timeout: 25000 })
    await page.getByRole('button', { name: '停止录音' }).click()
    await expect(mic).toBeEnabled({ timeout: 25000 })
    await expect(input).toHaveValue(/^前.*早上.*后$/)
    await expect(input).not.toHaveAttribute('readonly')
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})
