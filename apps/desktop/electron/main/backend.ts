import { execFile, spawn, type ChildProcess } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { promisify } from 'node:util'
import { app } from 'electron'
import log from 'electron-log/main'

const executeFile = promisify(execFile)
const repairIdPattern = /^[0-7][0-9A-HJKMNP-TV-Z]{25}$/
const repairMarker = 'YZPT_MAINTENANCE_REQUEST='
const drainTimeout = 180_000

interface BackendConnection {
  child: ChildProcess
  credentials: { baseUrl: string; token: string }
  desktopKey: string
  health: { status: string; workspace: string | null; repair_id?: string }
}

interface Preparation {
  workspace_path?: string | null
}

type SupervisorCommand = 'recover' | 'pending' | 'reject' | 'apply' | 'verify' | 'commit' | 'rollback'

class BackendTerminationError extends Error {}

function exited(child: ChildProcess): boolean {
  return !child.pid || child.exitCode !== null || child.signalCode !== null
}

function untilExit(child: ChildProcess, timeout: number): Promise<boolean> {
  if (exited(child)) return Promise.resolve(true)
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      child.off('exit', onExit)
      resolve(false)
    }, timeout)
    function onExit() {
      clearTimeout(timer)
      resolve(true)
    }
    child.once('exit', onExit)
  })
}

export class Backend {
  private connection?: BackendConnection
  private stopping = false
  private restarts = 0
  private restartTask?: Promise<void>
  private repairTask?: Promise<void>
  private repairs = new Set<string>()
  private expectedExits = new WeakSet<ChildProcess>()
  onChange?: (ready: boolean) => void

  get child() {
    return this.connection?.child
  }

  get credentials() {
    return this.connection?.credentials ?? { baseUrl: '', token: '' }
  }

  private get root() {
    return app.isPackaged
      ? join(process.resourcesPath, 'backend')
      : join(app.getAppPath(), '../../backend')
  }

  private get python() {
    return app.isPackaged
      ? join(process.resourcesPath, 'python/python.exe')
      : join(this.root, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')
  }

  private get supervisorScript() {
    return join(this.root, 'repair_supervisor.py')
  }

  private get managed() {
    return !app.isPackaged && existsSync(this.supervisorScript)
  }

  private environment() {
    return {
      ...process.env,
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
      YZPT_CONFIG: app.getPath('userData'),
      YZPT_MANAGED_BACKEND: this.managed ? '1' : undefined,
      YZPT_REPAIR_VERIFY: undefined,
    }
  }

  private async supervisor(command: SupervisorCommand, id?: string): Promise<string> {
    const { stdout } = await executeFile(this.python, [this.supervisorScript, command, ...(id ? [id] : [])], {
      cwd: this.root,
      windowsHide: true,
      encoding: 'utf8',
      timeout: command === 'verify' ? 135_000 : 20_000,
      maxBuffer: 64 * 1024,
      env: this.environment(),
    })
    return stdout
  }

  async start(): Promise<void> {
    if (!existsSync(this.python)) throw new Error('Python 3.11 环境未安装：uv sync --directory backend')
    if (this.managed) await this.supervisor('recover')
    this.adopt(await this.launch())
  }

  private async launch(verifyId?: string): Promise<BackendConnection> {
    const token = randomBytes(32).toString('hex')
    const desktopKey = randomBytes(32).toString('hex')
    const child = spawn(this.python, ['-m', 'app'], {
      cwd: this.root,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: {
        ...this.environment(),
        YZPT_TOKEN: token,
        YZPT_DESKTOP_KEY: desktopKey,
        YZPT_REPAIR_VERIFY: verifyId,
        YZPT_ORIGINS: `${process.env.ELECTRON_RENDERER_URL || 'http://127.0.0.1:5173'},null`,
      },
    })
    child.stderr?.on('data', (data) => log.info(String(data)))
    try {
      const port = await this.readPort(child)
      const baseUrl = `http://127.0.0.1:${port}`
      const deadline = Date.now() + 30_000
      while (Date.now() < deadline && !exited(child)) {
        try {
          const response = await fetch(`${baseUrl}/health`, {
            headers: { Authorization: `Bearer ${token}` },
            signal: AbortSignal.timeout(1000),
          })
          if (response.ok) {
            const health = await response.json() as BackendConnection['health']
            if (health.status === 'ready' && !exited(child)) return {
              child, credentials: { baseUrl, token }, desktopKey, health,
            }
          }
        } catch {
          /* Wait for the listener to enter the ASGI lifecycle. */
        }
        await delay(150)
      }
      throw new Error('后端健康检查失败')
    } catch (error) {
      await this.killTree(child)
      throw error
    }
  }

  private readPort(child: ChildProcess): Promise<number> {
    return new Promise((resolve, reject) => {
      let partial = ''
      const timeout = setTimeout(() => reject(new Error('后端启动超时')), 30_000)
      child.stdout?.setEncoding('utf8').on('data', (data: string) => {
        const lines = (partial + data).split('\n')
        partial = (lines.pop() ?? '').slice(-512)
        for (const raw of lines) {
          const line = raw.trimEnd()
          const port = /^YZPT_READY_PORT=(\d{1,5})$/.exec(line)
          if (port && Number(port[1]) > 0 && Number(port[1]) <= 65535) {
            clearTimeout(timeout)
            resolve(Number(port[1]))
          } else if (line.startsWith(repairMarker) && this.child === child) {
            this.enqueueRepair(line.slice(repairMarker.length))
          }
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
  }

  private adopt(connection: BackendConnection) {
    if (exited(connection.child)) throw new Error('后端在接管前已退出')
    this.connection = connection
    connection.child.once('exit', () => {
      if (this.stopping || this.expectedExits.has(connection.child) || this.connection !== connection) return
      this.notify(false)
      if (this.repairTask || this.restarts++ !== 0) return
      this.restartTask = this.launch()
        .then((next) => {
          this.adopt(next)
          if (!this.stopping) this.notify(true)
        })
        .catch((error) => log.error(error))
    })
    if (this.managed) void this.supervisor('pending').then((output) => {
      if (this.connection === connection) {
        for (const id of output.split(/\r?\n/)) this.enqueueRepair(id.trim())
      }
    }).catch((error) => log.warn('无法读取待处理的后端修复', String(error)))
  }

  private notify(ready: boolean) {
    try {
      this.onChange?.(ready)
    } catch (error) {
      log.warn('无法通知工作台后端状态', String(error))
    }
  }

  private enqueueRepair(id: string) {
    if (!this.managed || this.stopping || !repairIdPattern.test(id) || !this.connection) return
    this.repairs.add(id)
    if (this.repairTask) return
    this.repairTask = this.processRepairs().finally(() => { this.repairTask = undefined })
  }

  private async processRepairs() {
    while (this.repairs.size && !this.stopping) {
      const id = this.repairs.values().next().value!
      try {
        await this.repair(id)
      } catch (error) {
        log.error('后端修复未完成', id, String(error))
      } finally {
        this.repairs.delete(id)
      }
    }
  }

  private control(connection: BackendConnection, path: string, timeout = 2000) {
    return fetch(`${connection.credentials.baseUrl}${path}`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${connection.credentials.token}`,
        'X-Desktop-Key': connection.desktopKey,
      },
      signal: AbortSignal.timeout(timeout),
    })
  }

  private async prepare(connection: BackendConnection, path: string): Promise<Preparation> {
    const deadline = Date.now() + drainTimeout
    while (!this.stopping && !exited(connection.child) && Date.now() < deadline) {
      const response = await this.control(connection, `${path}/prepare`).catch(() => undefined)
      if (response?.ok) {
        const preparation = await response.json().catch(() => undefined) as Preparation | undefined
        if (preparation && typeof preparation === 'object') return preparation
      } else if (response && response.status !== 409) {
        throw new Error(`后端拒绝启动修复 (${response.status})`)
      }
      await delay(350)
    }
    throw new Error('后端尚未完成当前工作，修复已结束')
  }

  private async repair(id: string) {
    const previous = this.connection!
    const path = `/internal/backend-maintenance/${id}`
    let applyStarted = false
    let committed = false
    let disconnected = false
    let candidate: BackendConnection | undefined
    try {
      const expected = await this.prepare(previous, path)
      disconnected = true
      this.notify(false)
      await this.shutdown(previous)
      if (this.stopping) throw new Error('应用正在退出')
      applyStarted = true
      await this.supervisor('apply', id)
      await this.supervisor('verify', id)
      if (this.stopping) throw new Error('应用正在退出')
      candidate = await this.launch(id)
      if (candidate.health.repair_id !== id) throw new Error('后端健康检查未确认修复版本')
      if ('workspace_path' in expected && candidate.health.workspace !== expected.workspace_path)
        throw new Error('后端未恢复原项目')
      if (this.stopping || exited(candidate.child)) throw new Error('后端验证中断')
      // The renderer still holds the previous credentials until commit and adoption are complete.
      const released = await this.control(candidate, `${path}/release`)
      if (!released.ok) throw new Error('后端未解除验证状态')
      await this.supervisor('commit', id)
      committed = true
      this.adopt(candidate)
      if (!this.stopping) this.notify(true)
      const resumed = await this.control(candidate, `${path}/resume`, 10_000).catch(() => undefined)
      if (!resumed?.ok) log.warn('后端修复已生效，但原 Agent 任务未能自动继续', id, resumed?.status)
      log.info('后端修复已验证', id)
    } catch (error) {
      if (candidate) await this.shutdown(candidate)
      // Source files must not be rolled back while a candidate could still be running.
      if (applyStarted && error instanceof BackendTerminationError) throw error
      if (applyStarted) {
        if (!committed) await this.supervisor('rollback', id)
      } else {
        try {
          await this.supervisor('reject', id)
        } finally {
          if (!exited(previous.child)) {
            const response = await this.control(previous, `${path}/release`).catch(() => undefined)
            if (!response?.ok && disconnected && !exited(previous.child))
              throw new Error('后端修复暂停状态未解除')
          }
        }
      }
      if (!this.stopping) {
        if (exited(previous.child)) {
          this.adopt(await this.launch())
          this.notify(true)
        } else if (disconnected) {
          this.notify(true)
        }
      }
      throw error
    }
  }

  async grant(path: string, mode: 'selected' | 'source' = 'selected'): Promise<void> {
    const connection = this.connection
    if (!connection) throw new Error('后端尚未就绪')
    const response = await fetch(`${connection.credentials.baseUrl}/api/v1/grants`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${connection.credentials.token}`,
        'X-Desktop-Key': connection.desktopKey,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ path, mode }),
    })
    if (!response.ok) throw new Error('路径授权失败')
  }

  private async killTree(child: ChildProcess): Promise<void> {
    if (exited(child)) return
    if (process.platform === 'win32') {
      try {
        await executeFile('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
          windowsHide: true,
          timeout: 5000,
        })
      } catch {
        if (!exited(child)) child.kill('SIGKILL')
      }
    } else child.kill('SIGKILL')
    if (!await untilExit(child, 3000)) throw new BackendTerminationError('后端进程未退出')
  }

  private async shutdown(connection: BackendConnection): Promise<void> {
    const { child } = connection
    if (exited(child)) return
    this.expectedExits.add(child)
    try {
      await this.control(connection, '/shutdown', 10_000)
      if (await untilExit(child, 2000)) return
    } catch (error) {
      log.warn(error)
    }
    await this.killTree(child)
  }

  async stop(): Promise<void> {
    this.stopping = true
    await this.repairTask
    await this.restartTask
    if (this.connection) await this.shutdown(this.connection)
  }
}
