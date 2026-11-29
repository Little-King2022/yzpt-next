import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { execFileSync } from 'node:child_process'
import { mkdtemp, readdir, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// Use the configured model in a disposable workspace. The extra loopback profile lets the
// renderer exercise an actual connection failure without changing the user's provider.
const prepare = String.raw`
import sys, shutil, sqlite3
from pathlib import Path
from app.core import Settings, sqlite_readonly_uri
from app.agent.config import ModelConfiguration
source, config, target = map(Path, sys.argv[1:])
ws = target / "中文 推荐项目"
shutil.copytree(source, ws, ignore=shutil.ignore_patterns("yzpt.db*", "yzpt.backup-*"))
with sqlite3.connect(sqlite_readonly_uri(source / "yzpt.db"), uri=True) as a, sqlite3.connect(ws / "yzpt.db") as b:
    a.backup(b)
origin, tmp = Settings(config), Settings(target / "settings")
model = ModelConfiguration(origin).read()
ModelConfiguration(tmp).install_snapshot(model, origin)
profiles = tmp.read()["agent_profiles"]
profiles["profiles"].append({"id":"offline","name":"Offline","enabled":True,"base_url":"http://127.0.0.1:1/v1","models":[{"model_id":"offline","enabled":True,"request_timeout":3}],"selected_model_id":"offline"})
tmp.write({"last_workspace":str(ws), "recent":[str(ws)], "agent_read_only":True, "agent_profiles":profiles,
           "agent_web_search":False, "agent_mcp_connections":[]})
`

test('live recommendations use the project, successful result and failed run', async () => {
  const source = process.env.YZPT_LIVE_WORKSPACE,
    config = process.env.YZPT_LIVE_MODEL_CONFIG
  test.skip(!source || !config, 'A live project and configured provider are required')
  test.setTimeout(360000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-recommend-'))
  try {
    execFileSync(
      resolve(
        process.platform === 'win32'
          ? '../../backend/.venv/Scripts/python.exe'
          : '../../backend/.venv/bin/python',
      ),
      ['-', source!, config!, directory],
      { input: prepare, cwd: resolve('../../backend') },
    )
    const app = await electron.launch({
      args: [resolve('.')],
      env: {
        ...process.env,
        YZPT_USER_DATA: join(directory, 'settings'),
        YZPT_AGENT_READ_ONLY: '1',
        ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      },
    })
    try {
      const page = await workbenchWindow(app)
      page.on('response', async (r) => {
        if (!r.url().endsWith('/agent/recommendations')) return
        const body = await r.json().catch(() => ({}))
        console.log(
          'recommendations',
          r.status(),
          body.code || r.request().timing().responseEnd,
          body.items?.map((i: { fact_ids: string[] }) => i.fact_ids),
        )
      })
      const suggestions = page.locator('.suggestion')
      const input = page.locator('.composer textarea')
      const collect = async (stage: string) => {
        await expect(suggestions.nth(2)).toBeVisible({ timeout: 100000 })
        const texts = await suggestions.allTextContents()
        expect(texts.length).toBeLessThanOrEqual(4)
        console.log(stage, texts)
      }
      await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible({ timeout: 30000 })
      await collect('home')
      await input.fill('保留这段草稿')
      const readTask = suggestions
        .filter({ hasText: /查看|统计|列出|核对|汇总|梳理|检查|盘点/ })
        .first()
      const choice = (await readTask.count()) ? readTask : suggestions.first()
      const text = await choice.innerText()
      const sent = page.waitForResponse(
        (r) => r.url().endsWith('/agent/runs') && r.request().method() === 'POST',
      )
      await choice.click()
      const root = await (await sent).json()
      expect(root.prompt).toBe(text)
      await expect(input).toHaveValue('保留这段草稿')
      await expect(page.locator('.pane-header .status-tag.completed')).toBeVisible({
        timeout: 150000,
      })
      await collect('completed')
      await input.fill('')
      await page.getByRole('button', { name: '编辑推荐' }).first().click()
      await expect(input).toHaveValue(await suggestions.first().innerText())
      await input.press('End')
      await input.pressSequentially('。')
      async function choose(key: string) {
        await page.evaluate(async (k) => {
          const { useAgent } = await import('/src/stores/agent.ts' as string)
          await useAgent().chooseModel(k)
        }, key)
      }
      await choose(JSON.stringify(['offline', 'offline']))
      const next = page.waitForResponse(
        (r) => r.url().endsWith('/agent/runs') && r.request().method() === 'POST',
      )
      await page.locator('.send-button').click()
      const failed = await (await next).json()
      expect(failed.id).not.toBe(root.id)
      expect(failed.conversation_id).toBe(root.conversation_id)
      await expect(page.locator('.pane-header .status-tag.failed')).toBeVisible({ timeout: 40000 })
      await choose(JSON.stringify([root.model_selection.profile_id, root.model_selection.model_id]))
      await collect('failed')
      expect((await suggestions.allTextContents()).join(' ')).toMatch(
        /模型|连接|连通|网络|服务商|供应商|接口/,
      )
    } finally {
      await app.close()
    }
  } finally {
    const logs = join(directory, 'settings', 'logs')
    for (const file of await readdir(logs).catch(() => [] as string[])) {
      if (!file.startsWith('backend-')) continue
      const content = await readFile(join(logs, file), 'utf8')
      for (const entry of content.match(
        /Generated \d+ recommendations in [\d.]+s \(\d+ model requests\)/g,
      ) || [])
        console.log(entry)
    }
    await rm(directory, { recursive: true, force: true })
  }
})
