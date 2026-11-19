import { spawn, type ChildProcess } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { join } from 'node:path'
import { existsSync } from 'node:fs'
import { app } from 'electron'
import log from 'electron-log/main'

export class Backend {
  child?: ChildProcess
  credentials = { baseUrl: '', token: '' }
  private desktopKey = ''
  private stopping = false
  private restarts = 0
  private restartTask?: Promise<void>
  onChange?: (ready: boolean) => void

  async start(): Promise<void> {
    this.stopping = false
    this.credentials.token = randomBytes(32).toString('hex')
    this.desktopKey = randomBytes(32).toString('hex')
    const root = app.isPackaged
      ? join(process.resourcesPath, 'backend')
      : join(app.getAppPath(), '../../backend')
    const python = app.isPackaged
      ? join(process.resourcesPath, 'python/python.exe')
      : join(root, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')
    if (!existsSync(python)) throw new Error('Python 3.11 环境未安装：uv sync --directory backend')
    const child = spawn(python, ['-m', 'app'], {
      cwd: root,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: {
        ...process.env,
        PYTHONUTF8: '1',
        PYTHONIOENCODING: 'utf-8',
        YZPT_TOKEN: this.credentials.token,
        YZPT_DESKTOP_KEY: this.desktopKey,
        YZPT_CONFIG: app.getPath('userData'),
        YZPT_ORIGINS: `${process.env.ELECTRON_RENDERER_URL || 'http://127.0.0.1:5173'},null`,
      },
    })
    this.child = child
    child.stderr?.on('data', (data) => log.info(String(data)))
    try {
      const port = await new Promise<number>((resolve, reject) => {
        let output = ''
        const timeout = setTimeout(() => reject(new Error('后端启动超时')), 30000)
        child.stdout?.on('data', (data) => {
          output += String(data)
          const match = output.match(/YZPT_READY_PORT=(\d+)/)
          if (match) {
            clearTimeout(timeout)
            resolve(Number(match[1]))
          }
        })
        child.once('error', (error) => {
          clearTimeout(timeout)
          reject(error)
        })
        child.once('exit', (code) => {
          clearTimeout(timeout)
          reject(new Error(`后端退出：${code}`))
        })
      })
      this.credentials.baseUrl = `http://127.0.0.1:${port}`
      const deadline = Date.now() + 30000
      let ready = false
      while (Date.now() < deadline && child.exitCode === null) {
        try {
          const response = await fetch(`${this.credentials.baseUrl}/health`, {
            headers: { Authorization: `Bearer ${this.credentials.token}` },
            signal: AbortSignal.timeout(1000),
          })
          if (response.ok) {
            ready = true
            break
          }
        } catch {
          /* Wait for the listener to enter the ASGI lifecycle. */
        }
        await new Promise((resolve) => setTimeout(resolve, 150))
      }
      if (!ready) throw new Error('后端健康检查失败')
    } catch (error) {
      await this.killTree(child)
      throw error
    }
    child.once('exit', () => {
      if (this.stopping) return
      this.onChange?.(false)
      if (this.restarts++ === 0) {
        this.restartTask = this.start()
          .then(() => this.onChange?.(true))
          .catch((error) => log.error(error))
      }
    })
  }

  async grant(path: string): Promise<void> {
    const response = await fetch(`${this.credentials.baseUrl}/api/v1/grants`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${this.credentials.token}`,
        'X-Desktop-Key': this.desktopKey,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ path }),
    })
    if (!response.ok) throw new Error('路径授权失败')
  }

  private async killTree(child: ChildProcess): Promise<void> {
    if (!child.pid || child.exitCode !== null) return
    await new Promise<void>((resolve) => {
      const killer = spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
        windowsHide: true,
        stdio: 'ignore',
      })
      killer.on('error', () => {
        child.kill()
        resolve()
      })
      killer.on('exit', () => resolve())
    })
  }

  async stop(): Promise<void> {
    this.stopping = true
    await this.restartTask
    const child = this.child
    if (!child) return
    try {
      await fetch(`${this.credentials.baseUrl}/shutdown`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${this.credentials.token}` },
        signal: AbortSignal.timeout(10000),
      })
      const deadline = Date.now() + 2000
      while (child.exitCode === null && Date.now() < deadline)
        await new Promise((resolve) => setTimeout(resolve, 100))
    } catch (error) {
      log.warn(error)
    }
    await this.killTree(child)
  }
}
