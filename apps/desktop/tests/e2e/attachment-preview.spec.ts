import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { createServer } from 'node:http'
import { mkdtemp, mkdir, readFile } from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('attachment cards and document preview navigation use real backend content', async () => {
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-attachments-'))
  const workspace = join(directory, '中文 工作区')
  await mkdir(workspace)
  execFileSync(resolve(process.platform === 'win32' ? '../../backend/.venv/Scripts/python.exe' : '../../backend/.venv/bin/python'), ['-', directory], {
    input: `
import sys
import wave
from pathlib import Path
from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from PIL import Image
root = Path(sys.argv[1])
(root / 'notes.txt').write_text('Wheat field notes', encoding='utf-8')
doc = Document(); doc.add_paragraph('Wheat Word notes'); doc.save(root / 'notes.docx')
book = Workbook(); book.active.title = 'Wheat'
for i in range(105): book.active.append([i, 0])
book.create_sheet('Rice').append(['Rice plot', 0]); book.save(root / 'plots.xlsx')
pdf = PdfWriter()
for i in range(2):
    page = pdf.add_blank_page(width=300, height=400)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): pdf._add_object(font)})})
    stream = DecodedStreamObject(); stream.set_data(f'BT /F1 18 Tf 30 300 Td (Wheat PDF page {i+1}) Tj ET'.encode())
    page[NameObject('/Contents')] = pdf._add_object(stream)
pdf.write(root / 'pages.pdf')
Image.new('RGB', (300, 200), 'green').save(root / 'photo.png')
with wave.open(str(root / 'sound.wav'), 'wb') as sound:
    sound.setnchannels(1); sound.setsampwidth(2); sound.setframerate(16000); sound.writeframes(bytes(32000))
`,
  })
  // Local HTTP model fixture verifies UI integration; actual vision is covered separately.
  const server = createServer(async (request, response) => {
    for await (const _ of request) {
      /* Drain request. */
    }
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    const chunk = (delta: object, finish: string | null = null) =>
      `data: ${JSON.stringify({ id: 'attachments', object: 'chat.completion.chunk', created: 1, model: 'fixture', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`
    response.end(
      chunk({ role: 'assistant', content: '附件已收到' }) + chunk({}, 'stop') + 'data: [DONE]\n\n',
    )
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Missing server port')
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  const previousClipboard = await app.evaluate(({ clipboard }) => clipboard.readText())
  try {
    const page = await workbenchWindow(app)
    const errors: string[] = []
    const remoteRequests: string[] = []
    page.on('pageerror', (error) => errors.push(error.message))
    page.on('request', (request) => {
      if (/^https?:/.test(request.url()) && !/^http:\/\/127\.0\.0\.1:/.test(request.url()))
        remoteRequests.push(request.url())
    })
    await page.route(/^https?:\/\/(?!127\.0\.0\.1:)/, (route) => route.abort())
    await expect(page.locator('.launcher-tile.primary')).toBeVisible()
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, workspace)
    await page.locator('.launcher-tile.primary').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: '选择', exact: true }).click()
    await dialog.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
    await page.evaluate(async (port) => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      unwrap(
        await api().PUT('/api/v1/agent/profiles', {
          body: {
            active_profile_id: 'fixture',
            profiles: [{ id: 'fixture', name: 'Fixture', provider: 'openai-compatible',
              base_url: `http://127.0.0.1:${port}/v1`, selected_model_id: 'fixture', models: [{ model_id: 'fixture' }] }],
          },
        }),
      )
    }, address.port)
    await page.reload()
    await expect(page.locator('.conversation')).toBeVisible()
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useAgent } = await import('/src/stores/agent.ts' as string)
          return useAgent().config?.configured
        }),
      )
      .toBe(true)
    for (const name of [
      'notes.txt',
      'notes.docx',
      'plots.xlsx',
      'pages.pdf',
      'photo.png',
      'sound.wav',
    ]) {
      const data = (await readFile(join(directory, name))).toString('base64')
      await page.evaluate(
        async ({ name, data }) => {
          const { useAgent } = await import('/src/stores/agent.ts' as string)
          const bytes = Uint8Array.from(atob(data), (char) => char.charCodeAt(0))
          await useAgent().attachBlob(name, new Blob([bytes]))
        },
        { name, data },
      )
    }
    const composer = page.locator('.composer-tokens')
    await expect(composer.locator('.attachment-chip')).toHaveCount(6)
    await expect(composer.locator('.attachment-tile img')).toBeVisible()
    await composer.getByRole('button', { name: /notes.txt/ }).click()
    await expect(page.locator('.preview-text')).toHaveText('Wheat field notes')
    await composer.getByRole('button', { name: /notes.docx/ }).click()
    await expect(page.locator('.vue-office-docx')).toContainText('Wheat Word notes')
    await composer.getByRole('button', { name: /plots.xlsx/ }).click()
    await expect(page.locator('.vue-office-excel canvas')).toBeVisible()
    const excelWidth = () =>
      page
        .locator('.vue-office-excel canvas')
        .evaluate((canvas) => canvas.getBoundingClientRect().width)
    const initialExcelWidth = await excelWidth()
    await page.getByRole('button', { name: '最大化', exact: true }).click()
    await expect.poll(excelWidth).toBeGreaterThan(initialExcelWidth + 100)
    await page.getByRole('button', { name: '还原', exact: true }).click()
    await expect.poll(excelWidth).toBeLessThan(initialExcelWidth + 10)
    const rice = page.locator('.x-spreadsheet-bottombar li').filter({ hasText: /^Rice$/ })
    await rice.click()
    await expect(rice).toHaveClass(/active/)
    const divider = page.getByRole('separator').last()
    await divider.focus()
    await page.keyboard.press('Shift+ArrowLeft')
    await expect.poll(excelWidth).toBeGreaterThan(initialExcelWidth + 30)
    await expect(rice).toHaveClass(/active/)
    await page.keyboard.press('Shift+ArrowRight')
    await expect.poll(excelWidth).toBeLessThan(initialExcelWidth + 10)
    await page.screenshot({ path: '../../artifacts/attachment-preview-excel.png' })
    expect(
      await page.evaluate(async () => {
        const { useAgent } = await import('/src/stores/agent.ts' as string)
        const { authorizedFetch } = await import('/src/api/client.ts' as string)
        const file = useAgent().attachments.find(
          (item: { name: string }) => item.name === 'pages.pdf',
        )
        return (
          await (await authorizedFetch(`/api/v1/agent/attachments/${file.id}/content`)).text()
        ).includes('Wheat PDF page 1')
      }),
    ).toBe(true)
    await composer.getByRole('button', { name: /pages.pdf/ }).click()
    await expect(page.locator('.pdfViewer .page')).toHaveCount(2)
    await expect(page.locator('.pdfViewer .textLayer')).toContainText([
      'Wheat PDF page 1',
      'Wheat PDF page 2',
    ])
    await expect(page.locator('.pdf-preview button')).toHaveCount(0)
    const pdfWidth = () =>
      page
        .locator('.pdfViewer .page')
        .first()
        .evaluate((element) => element.getBoundingClientRect().width)
    const initialPdfWidth = await pdfWidth()
    await page.getByRole('button', { name: '最大化', exact: true }).click()
    await expect.poll(pdfWidth).toBeGreaterThan(initialPdfWidth + 100)
    await page.getByRole('button', { name: '还原', exact: true }).click()
    await expect.poll(pdfWidth).toBeLessThan(initialPdfWidth + 10)
    const line = page
      .locator('.pdfViewer .textLayer span')
      .filter({ hasText: /^Wheat PDF page 1$/ })
    await line.scrollIntoViewIfNeeded()
    const bounds = await line.boundingBox()
    if (!bounds) throw new Error('PDF text has no bounds')
    await page.mouse.move(bounds.x + 1, bounds.y + bounds.height / 2)
    await page.mouse.down()
    await page.mouse.move(bounds.x + bounds.width - 1, bounds.y + bounds.height / 2, { steps: 12 })
    await page.mouse.up()
    await page.screenshot({ path: '../../artifacts/pdf-copy-selection.png' })
    await expect
      .poll(() => page.evaluate(() => window.getSelection()?.toString()))
      .toContain('Wheat PDF page 1')
    await page.keyboard.press('ControlOrMeta+c')
    await expect
      .poll(() => app.evaluate(({ clipboard }) => clipboard.readText()))
      .toContain('Wheat PDF page 1')
    await page.locator('.pdf-scroll').hover()
    await page.mouse.wheel(0, 600)
    await expect
      .poll(() => page.locator('.pdf-scroll').evaluate((element) => element.scrollTop))
      .toBeGreaterThan(100)
    await expect(page.locator('.pdfViewer .page').nth(1).locator('.textLayer')).toContainText(
      'Wheat PDF page 2',
    )
    await page.screenshot({ path: '../../artifacts/attachment-preview-pdf.png' })
    expect(
      await page.evaluate(async () => (await fetch('/pdfjs/cmaps/UniGB-UCS2-H.bcmap')).status),
    ).toBe(200)
    await composer.getByRole('button', { name: /sound.wav/ }).click()
    await expect(page.locator('audio')).toBeVisible()
    await expect
      .poll(() => page.locator('audio').evaluate((audio: HTMLAudioElement) => audio.duration))
      .toBe(1)
    await composer
      .locator('.attachment-chip')
      .filter({ hasText: 'sound.wav' })
      .getByRole('button', { name: '删除', exact: true })
      .click()
    await page.getByRole('textbox', { name: '任务目标', exact: true }).fill('检查附件')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const bubble = page.locator('.user-bubble')
    await expect(bubble.locator('.attachment-chip')).toHaveCount(5)
    const cards = await bubble.locator('.attachment-chip').evaluateAll((items) =>
      items.map((item) => {
        const box = item.getBoundingClientRect()
        return { x: box.x, y: box.y, width: box.width }
      }),
    )
    expect(cards[0]!.y).toBe(cards[1]!.y)
    expect(cards[0]!.x).toBe(cards[2]!.x)
    expect(cards[0]!.x).toBe(cards[4]!.x)
    expect(cards.every((card) => Math.abs(card.width - cards[0]!.width) < 1)).toBe(true)
    await expect(bubble.locator('.attachment-remove')).toHaveCount(0)
    await expect(bubble.locator('.attachment-tile img')).toBeVisible()
    await bubble.getByRole('button', { name: /notes.txt/ }).click()
    await expect(page.locator('.preview-text')).toHaveText('Wheat field notes')
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useAgent } = await import('/src/stores/agent.ts' as string)
          return useAgent().turns.at(-1)?.status
        }),
      )
      .toBe('completed')
    await page.screenshot({ path: '../../artifacts/attachment-preview-desktop.png' })
    if (process.env.YZPT_E2E_REAL_PDF) {
      const data = (await readFile(process.env.YZPT_E2E_REAL_PDF)).toString('base64')
      await page.evaluate(async (data) => {
        const { useAgent } = await import('/src/stores/agent.ts' as string)
        await useAgent().attachBlob(
          '原始附件.pdf',
          new Blob([Uint8Array.from(atob(data), (character) => character.charCodeAt(0))], {
            type: 'application/pdf',
          }),
        )
      }, data)
      await composer.getByRole('button', { name: /原始附件.pdf/ }).click()
      const text = page.locator('.pdfViewer .textLayer span').filter({ hasText: /\S/ }).first()
      await expect(text).toBeVisible()
      await text.click({ clickCount: 3 })
      const selection = await page.evaluate(() => window.getSelection()?.toString().trim() || '')
      expect(selection.length).toBeGreaterThan(0)
      await page.keyboard.press('ControlOrMeta+c')
      await expect
        .poll(async () =>
          (await app.evaluate(({ clipboard }) => clipboard.readText())).replace(/\s/g, ''),
        )
        .toContain(selection.replace(/\s/g, ''))
    }
    expect(errors).toEqual([])
    expect(remoteRequests).toEqual([])
  } finally {
    await app.evaluate(({ clipboard }, text) => clipboard.writeText(text), previousClipboard)
    await app.close()
    await new Promise<void>((resolve) => server.close(() => resolve()))
  }
})
