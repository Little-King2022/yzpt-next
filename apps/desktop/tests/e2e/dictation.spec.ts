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
    env: { ...process.env, ELECTRON_RENDERER_URL: 'http://127.0.0.1:' + (process.env.YZPT_E2E_PORT || 5173),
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
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    const pet = page.locator('.pet-button:visible')
    await pet.click({ button: 'right' })
    await page.getByRole('menuitem', { name: '语音输入' }).click()
    const quick = page.locator('.quick-chat')
    const draft = quick.getByRole('textbox')
    await expect(draft).toHaveValue(/早上/, { timeout: 25000 })
    await quick.getByRole('button', { name: '停止录音' }).click()
    const quickMic = quick.getByRole('button', { name: '语音输入' })
    await expect(quickMic).toBeEnabled()
    await draft.fill('前替换后')
    await draft.evaluate((element: HTMLTextAreaElement) => element.setSelectionRange(1, 3))
    await quickMic.click()
    await expect(draft).toHaveValue(/^前.*早上.*后$/, { timeout: 25000 })
    await quick.getByRole('button', { name: '停止录音' }).click()
    await expect(draft).not.toHaveAttribute('readonly')
    await expect(quick.getByRole('button', { name: '发送', exact: true })).toBeEnabled()
    // The user may close quick chat while the native microphone permission dialog is still open.
    await page.evaluate(() => {
      const getStream = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
      navigator.mediaDevices.getUserMedia = async constraints => {
        document.body.dataset.micPending = 'true'
        await new Promise(resolve => window.addEventListener('grant-test-mic', resolve, { once: true }))
        const stream = await getStream(constraints)
        const track = stream.getAudioTracks()[0]
        const stop = track.stop.bind(track)
        track.stop = () => { stop(); document.body.dataset.micState = track.readyState }
        return stream
      }
    })
    await quickMic.click()
    await expect(page.locator('body')).toHaveAttribute('data-mic-pending', 'true')
    await page.keyboard.press('Escape')
    await expect(quick).toHaveCount(0)
    await page.evaluate(() => window.dispatchEvent(new Event('grant-test-mic')))
    await expect(page.locator('body')).toHaveAttribute('data-mic-state', 'ended')
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})

test('missing speech model prompts before microphone access in both workspaces', async () => {
  test.setTimeout(240_000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-speech-settings-'))
  const app = await electron.launch({
    args: [resolve('.')], env: { ...process.env, YZPT_USER_DATA: directory,
      YZPT_ASR_MODEL_DIR: join(directory, 'models/asr/sense-voice-small'),
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:' + (process.env.YZPT_E2E_PORT || 5173) },
  })
  try {
    const page = await workbenchWindow(app)
    await page.evaluate(() => {
      navigator.mediaDevices.getUserMedia = async () => {
        document.body.dataset.unexpectedMic = 'true'
        throw new Error('Unexpected capture')
      }
    })
    const prompt = page.getByRole('alertdialog')
    await page.getByRole('button', { name: '语音输入', exact: true }).click()
    await expect(prompt).toContainText('SenseVoice-Small')
    await prompt.getByRole('button', { name: '取消' }).click()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await page.locator('.pet-button:visible').click({ button: 'right' })
    await page.getByRole('menuitem', { name: '语音输入' }).click()
    await expect(prompt).toContainText('现在下载')
    await expect(page.locator('body')).not.toHaveAttribute('data-unexpected-mic', 'true')
    if (process.env.YZPT_E2E_ASR_DOWNLOAD === '1') {
      await prompt.getByRole('button', { name: '下载模型' }).click()
      const settings = page.locator('.speech-settings')
      await expect(settings).toBeVisible()
      await expect(settings).toContainText('已安装', { timeout: 180_000 })
      await settings.getByRole('button', { name: '删除' }).click()
      await expect(prompt).toContainText('回收站')
      await prompt.getByRole('button', { name: '删除' }).click()
      await expect(settings).toContainText('未安装')
      expect(existsSync(join(directory, 'models/asr/sense-voice-small/model.int8.onnx'))).toBe(false)
    } else {
      await prompt.getByRole('button', { name: '取消' }).click()
      await page.keyboard.press('Escape')
      await page.keyboard.press('ControlOrMeta+,')
      await page.getByRole('tab', { name: '语音输入' }).click()
      await expect(page.locator('.speech-settings')).toContainText('未安装')
    }
    await expect(page.locator('body')).not.toHaveAttribute('data-unexpected-mic', 'true')
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})
