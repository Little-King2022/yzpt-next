import { test, expect, _electron as electron, type Locator, type Page } from '@playwright/test'
import { createServer } from 'node:http'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { serveRecommendations } from './recommendationFixture'
import { workbenchWindow } from './workbench-window'
import { idleGestures } from '../../src/bot/petPlay'

async function openPetSwitch(page: Page) {
  await page.keyboard.press('ControlOrMeta+,')
  const dialog = page.locator('.settings-dialog')
  await dialog.getByRole('tab', { name: '外观', exact: true }).click()
  return dialog.getByRole('switch', { name: '显示小穗', exact: true })
}

async function capturePetPopup(page: Page, popup: Locator, filename: string) {
  const pet = (await page.locator('.pet-button:visible').boundingBox())!
  const box = (await popup.boundingBox())!
  const viewport = await page.evaluate(() => ({ width: innerWidth, height: innerHeight }))
  const x = Math.max(0, Math.floor(Math.min(box.x, pet.x) - 16))
  const y = Math.max(0, Math.floor(Math.min(box.y, pet.y) - 16))
  const right = Math.min(viewport.width, Math.ceil(Math.max(box.x + box.width, pet.x + pet.width) + 16))
  const bottom = Math.min(viewport.height, Math.ceil(Math.max(box.y + box.height, pet.y + pet.height) + 16))
  await page.screenshot({ clip: { x, y, width: right - x, height: bottom - y }, path: test.info().outputPath(filename) })
}

test('pet visibility is shared across workspaces and survives a desktop restart', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-pet-visibility-'))
  const launch = () => electron.launch({ args: [resolve('.')], env: {
    ...process.env, ELECTRON_RENDERER_URL: 'http://127.0.0.1:' + (process.env.YZPT_E2E_PORT || 5173),
    YZPT_USER_DATA: directory,
  } })
  const app = await launch()
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.welcome-pet')).toBeVisible()
    const toggle = await openPetSwitch(page)
    await expect(toggle).toBeChecked()
    await toggle.click()
    await expect(page.locator('.pet-button')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.start-page')).toBeVisible()
    await expect(page.locator('.classic-bot-dock')).toHaveCount(0)
    // Require restoration from the persisted settings even without the renderer cache.
    await page.evaluate(() => localStorage.removeItem('yzpt.appearance'))
  } finally {
    await app.close()
  }
  const restarted = await launch()
  try {
    const page = await workbenchWindow(restarted)
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.start-page')).toBeVisible()
    await expect(page.locator('.classic-bot-dock')).toHaveCount(0)
    const toggle = await openPetSwitch(page)
    await expect(toggle).not.toBeChecked()
    await toggle.click()
    await expect(page.locator('.start-page .pet-button')).toBeVisible()
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await expect(page.locator('.welcome-pet')).toBeVisible()
  } finally {
    await restarted.close()
  }
})

test('the dock follows a live run through both workspaces and opens the global Bot', async () => {
  test.setTimeout(150_000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-bot-dock-'))
  const project = join(directory, '小穗预览')
  await mkdir(project)
  let releaseThinking!: () => void
  const thinking = new Promise<void>(done => { releaseThinking = done })
  let releaseBot!: () => void
  const botReply = new Promise<void>(done => { releaseBot = done })
  const fullReply = '我在。已经帮你查看了委派任务，目前没有正在执行的委派。你可以在这里继续和我对话。'
    + '如果需要核对具体的运行记录，可以打开完整对话，查看这一轮查询使用的工具，以及工具返回的任务清单。稍后回到 Classic，也可以接着发消息。'
  const server = createServer(async (request, response) => {
    const chunks: Buffer[] = []
    for await (const part of request) chunks.push(Buffer.from(part))
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    if (serveRecommendations(body, response)) return
    if (!body.stream) {
      response.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({
        id: 'title', object: 'chat.completion', created: 1, model: body.model,
        choices: [{ index: 0, message: { role: 'assistant', content: '整数求和' }, finish_reason: 'stop' }],
      }))
      return
    }
    const tools = body.messages.filter((message: { role: string }) => message.role === 'tool')
    const chunk = (value: object, reason: string | null) => 'data: ' + JSON.stringify({
      id: 'chat', object: 'chat.completion.chunk', created: 1, model: body.model,
      choices: [{ index: 0, delta: value, finish_reason: reason }],
    }) + '\n\n'
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    let delta: object = { role: 'assistant', content: '计算结果为 5050。' }
    let finish = 'stop'
    if (JSON.stringify(body.messages).includes('小穗在吗')) {
      if (!tools.length) {
        response.write(chunk({ role: 'assistant', reasoning_content: '查询任务清单。' }, null))
        response.write(chunk({ reasoning_content: '确认当前记录。' }, null))
        await botReply
        const name = 'list_bot_delegations'
        delta = { tool_calls: [{ index: 0, id: 'call-bot-list', type: 'function', function: { name, arguments: '{}' } }] }
        finish = 'tool_calls'
      } else delta = { role: 'assistant', content: fullReply }
    } else if (tools.length < 2) {
      await thinking
      const call = tools.length
        ? { name: 'execute_native', arguments: JSON.stringify({ script: 'import time\ntime.sleep(6)\nprint(sum(range(1, 101)))' }) }
        : { name: 'load_capability', arguments: '{"id":"domain_compute"}' }
      delta = { role: 'assistant', tool_calls: [{ index: 0, id: 'call-' + call.name, type: 'function', function: call }] }
      finish = 'tool_calls'
    }
    response.end(chunk(delta, null) + chunk({}, finish) + 'data: [DONE]\n\n')
  })
  await new Promise<void>(done => server.listen(0, '127.0.0.1', done))
  const { port } = server.address() as { port: number }
  const app = await electron.launch({ args: [resolve('.')], env: {
    ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('YZPT_AGENT_'))),
    ELECTRON_RENDERER_URL: 'http://127.0.0.1:' + (process.env.YZPT_E2E_PORT || 5173),
    YZPT_USER_DATA: join(directory, 'settings'),
  } })
  try {
    const page = await workbenchWindow(app)
    const pet = page.locator('.bot-sprite:visible')
    await expect(pet).toHaveAttribute('data-motion', 'idle')
    const texture = await pet.evaluate(async el => {
      const image = new Image()
      image.src = getComputedStyle(el).backgroundImage.slice(5, -2)
      await image.decode()
      return [image.naturalWidth, image.naturalHeight]
    })
    expect(texture).toEqual([1536, 2288])
    await page.screenshot({ path: test.info().outputPath('agentic-welcome.png') })
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.start-page .bot-sprite')).toBeVisible()
    await pet.hover()
    await expect(page.locator('.pet-button:visible')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
    await pet.click()
    expect((await page.locator('.quick-chat').boundingBox())!.width).toBeLessThan(195)
    await expect(page.locator('.quick-chat .bot-card-heading')).toHaveText('小穗')
    await page.locator('.bot-card').getByRole('button', { name: '在 Agentic 查看完整对话' }).click()
    await expect(page.locator('.bot-pane-title')).toBeVisible()
    const connection = await page.evaluate(() => window.yzpt.backend())
    const config = await fetch(connection.baseUrl + '/api/v1/agent/profiles', {
      method: 'PUT', headers: { Authorization: 'Bearer ' + connection.token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ active_profile_id: 'local', profiles: [{ id: 'local', name: 'Local',
        provider: 'openai-compatible', base_url: 'http://127.0.0.1:' + port + '/v1',
        selected_model_id: 'fixture', models: [{ model_id: 'fixture', show_reasoning: true }] }] }),
    })
    expect(config.ok).toBe(true)
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, project)
    await page.locator('.launcher-tile.primary:visible').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: '选择', exact: true }).click()
    await dialog.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
    const composer = page.locator('.conversation textarea:visible')
    await composer.fill('计算 1 到 100 的整数和')
    await page.locator('.send-button:visible').click()
    await expect(page.locator('.composer-pet-rail .bot-sprite')).toHaveAttribute('data-motion', 'thinking')
    await page.screenshot({ path: test.info().outputPath('agentic-thinking.png') })
    await (await openPetSwitch(page)).click()
    await expect(page.locator('.composer-pet-rail')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.classic-bot-dock')).toHaveCount(0)
    await (await openPetSwitch(page)).click()
    await page.keyboard.press('Escape')
    await expect(pet).toHaveAttribute('data-motion', 'thinking')
    releaseThinking()
    await expect(pet).toHaveAttribute('data-motion', 'working')
    await page.locator('.classic-bot-dock:visible button').click()
    await expect(page.locator('.bot-card .bot-card-heading')).toHaveText('小穗')
    await page.screenshot({ path: test.info().outputPath('classic-working.png') })
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await expect(pet).toHaveAttribute('data-motion', 'working')
    await page.screenshot({ path: test.info().outputPath('agentic-working.png') })
    await expect(pet).toHaveAttribute('data-motion', 'completed')
    await expect(pet).toHaveAttribute('data-motion', 'idle')
    const walker = page.locator('.composer-pet-rail .pet-button')
    const origin = await page.locator('.composer-pet-rail').evaluate(el => el.getBoundingClientRect().left + el.clientLeft + parseFloat(getComputedStyle(el).paddingLeft))
    await expect(walker).toHaveAttribute('data-pose', 'walk-right')
    await expect(pet).toHaveCSS('background-position-y', '10%')
    const gait = await walker.evaluate(button => {
      const animation = button.getAnimations()[0]
      const duration = Number(animation.effect!.getTiming().duration)
      const originalTime = animation.currentTime
      const sprite = button.querySelector('.bot-sprite')!
      try {
        const samples = [0, .25, .5, .75, .97].map(fraction => {
          animation.currentTime = duration * fraction
          return { x: button.getBoundingClientRect().left, frame: getComputedStyle(sprite).backgroundPositionX }
        })
        return { duration, samples }
      } finally {
        animation.currentTime = originalTime
      }
    })
    expect(gait.duration).toBeGreaterThan(3000)
    const [startX, early, middle, late, endX] = gait.samples.map(sample => sample.x)
    expect(early - startX).toBeLessThan((middle - early) * 0.65)
    expect(endX - late).toBeLessThan((late - middle) * 0.65)
    expect(new Set(gait.samples.map(sample => sample.frame)).size).toBeGreaterThan(1)
    await expect(walker).toHaveAttribute('data-pose', 'salute')
    const farEdge = (await walker.boundingBox())!.x
    expect(farEdge - origin).toBeGreaterThan(45)
    expect(farEdge - origin).toBeLessThan((await walker.boundingBox())!.width)
    await expect(pet).toHaveCSS('background-position-y', '30%')
    await expect(walker).toHaveAttribute('data-pose', 'walk-left')
    await expect(pet).toHaveCSS('background-position-y', '20%')
    await expect.poll(async () => Math.abs((await walker.boundingBox())!.x - origin)).toBeLessThan(1)
    await pet.click()
    await expect(composer).toBeFocused()
    await composer.fill('稍后继续整理项目')
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    const start = (await pet.boundingBox())!
    const ribbon = (await page.locator('.ribbon-tabs:visible').boundingBox())!
    const target = { x: Math.round(ribbon.x + ribbon.width * .36), y: Math.round(ribbon.y + ribbon.height / 2) }
    await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2)
    await page.mouse.down()
    await page.mouse.move(target.x, target.y, { steps: 12 })
    await page.mouse.up()
    await expect(page.locator('.classic-bot-dock.floating')).toBeVisible()
    expect(await page.evaluate(p => !!document.elementFromPoint(p.x, p.y)?.closest('.pet-button'), target)).toBe(true)
    await expect(page.locator('.bot-card')).toHaveCount(0)
    await pet.click({ button: 'right' })
    const menu = page.getByRole('menu', { name: '小穗', exact: true })
    await expect(menu).toHaveAttribute('aria-orientation', 'horizontal')
    await expect(menu).toHaveCSS('flex-direction', 'row')
    await expect(menu).toHaveText('')
    await expect(menu.getByRole('menuitem', { name: '完整对话', exact: true })).toBeFocused()
    await page.keyboard.press('ArrowRight')
    await expect(menu.getByRole('menuitem', { name: '任务中心', exact: true })).toBeFocused()
    await capturePetPopup(page, menu, 'pet-menu.png')
    await page.getByRole('menuitem', { name: '任务中心', exact: true }).click()
    await expect(page.locator('.task-center:visible')).toBeVisible()
    await pet.click()
    const quick = page.locator('.bot-card')
    const input = quick.getByRole('textbox')
    await expect(input).toBeFocused()
    await input.fill('小穗在吗')
    await input.press('Enter')
    await expect(quick.locator('.quick-history')).toContainText('小穗在吗')
    const indicator = quick.getByRole('status')
    await expect(indicator).toHaveText('')
    const orbit = indicator.locator('.thinking-orbit circle').first()
    await expect(orbit).toBeVisible()
    await expect(orbit).not.toHaveAttribute('cx', (await orbit.getAttribute('cx'))!)
    await expect(quick.locator('.bot-card-heading')).toHaveText('小穗')
    await capturePetPopup(page, quick, 'bot-quick-thinking.png')
    await expect(quick).not.toContainText('查询任务清单')
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await expect(composer).toHaveValue('稍后继续整理项目')
    await expect(page.locator('.conversation:visible')).not.toContainText('小穗在吗')
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await pet.click()
    await quick.getByRole('button', { name: '在 Agentic 查看完整对话' }).click()
    await expect(page.locator('.bot-pane-title')).toBeVisible()
    const summary = page.getByRole('button', { name: /思考了 1 次/ })
    await expect(summary).toHaveAttribute('aria-expanded', 'false')
    await expect(summary.locator('.spine-title')).toHaveCSS('animation-name', 'agent-shimmer')
    const dot = summary.locator('.thinking-orbit circle').first()
    await expect(dot).toBeVisible()
    await expect(dot).not.toHaveAttribute('cx', (await dot.getAttribute('cx'))!)
    await expect(page.locator('.conversation:visible .reasoning')).toHaveCount(0)
    await summary.click()
    await expect(page.locator('.conversation:visible .reasoning p')).toContainText('查询任务清单')
    await summary.click()
    releaseBot()
    await expect(summary).toContainText('调用了 1 个工具')
    await expect(page.locator('.conversation:visible .markdown-body')).toContainText(fullReply)
    await expect(summary).toHaveAttribute('aria-expanded', 'false')
    await summary.screenshot({ path: test.info().outputPath('bot-progress.png') })
    await summary.click()
    await expect(page.locator('.conversation:visible [data-tool="list_bot_delegations"] .step-io')).toBeVisible()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.task-center:visible')).toBeVisible()
    await pet.click()
    await expect(quick.locator('.quick-history')).toContainText('我在。')
    await expect(quick.getByRole('status')).toHaveCount(0)
    await expect(quick).not.toContainText(fullReply)
    await expect(quick).not.toContainText('查询任务清单')
    expect((await quick.boundingBox())!.width).toBeLessThan(210)
    await capturePetPopup(page, quick, 'bot-quick-chat.png')
    const initial = (await quick.boundingBox())!
    const handle = quick.getByRole('button', { name: '调整聊天框大小' })
    const grip = (await handle.boundingBox())!
    const x = grip.x + grip.width / 2, y = grip.y + grip.height / 2
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 112, y + 84, { steps: 8 })
    await page.mouse.up()
    await expect.poll(async () => (await quick.boundingBox())!.width).toBeCloseTo(initial.width + 112, 0)
    await expect.poll(async () => (await quick.boundingBox())!.height).toBeCloseTo(initial.height + 84, 0)
    await page.keyboard.press('Escape')
    await pet.click()
    await expect.poll(async () => (await quick.boundingBox())!.width).toBeCloseTo(initial.width + 112, 0)
    await handle.dblclick()
    await expect.poll(async () => (await quick.boundingBox())!.width).toBe(initial.width)
    await page.keyboard.press('Escape')
    await pet.click({ button: 'right' })
    await menu.getByRole('menuitem', { name: '归位', exact: true }).click()
    await expect(page.locator('.classic-bot-dock.floating')).toHaveCount(0)
  } finally {
    releaseThinking()
    releaseBot()
    await app.close()
    server.closeAllConnections()
    server.close()
  }
})

test('Classic restores a saved placement and resizes the chat above the pet', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-pet-size-'))
  const app = await electron.launch({ args: [resolve('.')], env: {
    ...process.env, YZPT_USER_DATA: directory,
    ELECTRON_RENDERER_URL: 'http://127.0.0.1:' + (process.env.YZPT_E2E_PORT || 5173),
  } })
  try {
    const page = await workbenchWindow(app)
    await page.evaluate(() => localStorage.setItem('yzpt.classic.pet-position.v1', JSON.stringify({ x: .9, y: .85 })))
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    const pet = page.locator('.classic-bot-dock.floating .pet-button')
    await expect(pet).toBeVisible()
    await expect.poll(() => page.evaluate(() => localStorage.getItem('yzpt.classic.pet-position.v1'))).toBeNull()
    await pet.click()
    const quick = page.locator('.quick-chat')
    await expect(quick).toHaveAttribute('data-side', 'top')
    const handle = quick.getByRole('button', { name: '调整聊天框大小' })
    const before = (await quick.boundingBox())!
    await handle.focus()
    await page.keyboard.press('ArrowLeft')
    await page.keyboard.press('ArrowUp')
    await expect.poll(async () => (await quick.boundingBox())!.width).toBeCloseTo(before.width + 12, 0)
    await expect.poll(async () => (await quick.boundingBox())!.height).toBeCloseTo(before.height + 12, 0)
    const resized = (await quick.boundingBox())!
    await expect.poll(async () => { const box = (await quick.boundingBox())!; return box.x + box.width }).toBeCloseTo(before.x + before.width, 0)
    await expect.poll(async () => { const box = (await quick.boundingBox())!; return box.y + box.height }).toBeCloseTo(before.y + before.height, 0)
    await page.reload()
    await pet.click()
    await expect.poll(async () => (await quick.boundingBox())!.width).toBeCloseTo(resized.width, 0)
  } finally { await app.close() }
})

test('idle play, directional gaze, and Classic drag placement', async () => {
  test.setTimeout(150000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-pet-play-'))
  const app = await electron.launch({ args: [resolve('.')], env: {
    ...process.env, ELECTRON_RENDERER_URL: 'http://127.0.0.1:' + (process.env.YZPT_E2E_PORT || 5173),
    YZPT_USER_DATA: directory,
  } })
  try {
    const page = await workbenchWindow(app)
    const pet = page.locator('.pet-button:visible')
    const sprite = pet.locator('.bot-sprite')
    await expect(pet).toBeVisible()
    await page.mouse.move(1, 1)
    const played: string[] = []
    const ambient = new RegExp('^(' + idleGestures.join('|') + ')$')
    for (let i = 0; i <= idleGestures.length; i++) {
      await expect.poll(() => pet.getAttribute('data-pose'), { intervals: [80] }).toMatch(ambient)
      const pose = (await pet.getAttribute('data-pose'))!
      played.push(pose)
      expect(await pet.evaluate(el => el.getAnimations({ subtree: true }).length)).toBeGreaterThan(0)
      await expect(pet).toHaveAttribute('data-pose', 'rest')
    }
    expect(played.slice(0, -1).sort()).toEqual([...idleGestures].sort())
    expect(played.at(-1)).not.toBe(played.at(-2))
    const box = (await pet.boundingBox())!
    const head = { x: box.x + box.width / 2, y: box.y + box.height * 0.56 }
    for (const [dx, dy, row, col] of [[0, -85, 90, 0], [90, 0, 90, 4], [0, 90, 100, 0], [-90, 0, 100, 4]]) {
      await page.mouse.move(head.x + dx, head.y + dy)
      await expect(pet).toHaveAttribute('data-pose', 'gaze')
      await expect(sprite).toHaveCSS('background-position-y', row + '%')
      await expect(sprite).toHaveCSS('background-position-x', -col * box.width + 'px')
    }
    await pet.click()
    await expect(pet).toHaveAttribute('data-pose', /^(wave|hop)$/)
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    const docked = (await pet.boundingBox())!
    const area = (await page.locator('.start-page').boundingBox())!
    const target = { x: area.x + area.width * 0.7, y: area.y + area.height * 0.4 }
    // The launch panel may still be sliding. Verify the exact pixel the user actually grabbed.
    const grabPoint = pet.evaluate(button => new Promise<{ x: number; y: number }>(done => {
      button.addEventListener('pointerdown', event => {
        if (!(event instanceof PointerEvent)) return
        const rect = button.getBoundingClientRect()
        done({ x: event.clientX - rect.left, y: event.clientY - rect.top })
      }, { once: true })
    }))
    await page.mouse.move(docked.x + docked.width / 2, docked.y + docked.height / 2)
    await page.mouse.down()
    const grabbed = await grabPoint
    await page.mouse.move(target.x, target.y, { steps: 10 })
    await page.mouse.up()
    const floating = page.locator('.classic-bot-dock.floating:visible')
    await expect(floating).toBeVisible()
    await expect(page.locator('.bot-card')).toHaveCount(0)
    const moved = (await pet.boundingBox())!
    expect(Math.abs(moved.x + grabbed.x - target.x)).toBeLessThan(2)
    expect(Math.abs(moved.y + grabbed.y - target.y)).toBeLessThan(2)
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await expect(page.locator('.welcome-pet:visible')).toBeVisible()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await page.reload()
    await expect(floating).toBeVisible()
    await expect.poll(async () => Math.abs((await pet.boundingBox())!.x - moved.x)).toBeLessThan(2)
    await pet.click({ button: 'right' })
    await page.getByRole('menuitem', { name: '归位' }).click()
    await expect(floating).toHaveCount(0)
    await expect.poll(async () => Math.abs((await pet.boundingBox())!.x - docked.x)).toBeLessThan(2)
  } finally {
    await app.close()
  }
})
