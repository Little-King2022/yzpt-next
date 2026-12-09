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
const checksMarker = 'YZPT_REPAIR_CHECKS='
/** Other work may hold the maintenance window this long after the staging turn has finished. */
const drainTimeout = 180_000
/** The staging turn itself may still write its answer, recommendations and memory. */
const originTimeout = 30 * 60_000
const verifyTimeout = 300_000

export type RepairPhase =
  | 'waiting' | 'applying' | 'verifying' | 'restarting'
  | 'applied' | 'rolled_back' | 'rejected' | 'rollback_failed'

export interface RepairProgress {
  id: string
  phase: RepairPhase
  /** Problem code of the work that holds the maintenance window while waiting. */
  waitingFor?: string
  checks?: string[]
  message?: string
  startedAt: number
  updatedAt: number
}

export type BackendRestartState = 'down' | 'up' | 'failed'

/** A planned backend restart while a repair is applied; the renderer waits instead of failing. */
export interface BackendRestart {
  id: string
  state: BackendRestartState
  /** Result of the repair once the backend answers again. */
  outcome?: 'applied' | 'rolled_back' | 'rejected'
  message?: string
  startedAt: number
  updatedAt: number
}

class RepairCancelled extends Error {}

function failureText(error: unknown): string {
  const stderr = (error as { stderr?: unknown })?.stderr
  const text = typeof stderr === 'string' && stderr.trim() ? stderr.trim() : error instanceof Error ? error.message : String(error)
  return text.slice(-4000)
}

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
  private startupTask?: Promise<void>
  private restartTask?: Promise<void>
  private repairTask?: Promise<void>
  private repairs = new Set<string>()
  private progress = new Map<string, RepairProgress>()
  private cancelled = new Set<string>()
  private expectedExits = new WeakSet<ChildProcess>()
  private restartWindow?: BackendRestart
  onChange?: (ready: boolean) => void
  onRepair?: (progress: RepairProgress) => void
  onRestart?: (restart: BackendRestart) => void

  /** The latest planned restart; a renderer reloaded while the backend is down reads it again. */
  get restart(): BackendRestart | undefined {
    return this.restartWindow
  }

  /** Progress of repairs this process supervised; the renderer reads it again after a reload. */
  get repairProgress(): RepairProgress[] {
    return [...this.progress.values()]
  }

  /** Cancel a repair that is still waiting for its maintenance window. */
  cancelRepair(id: string): boolean {
    if (this.progress.get(id)?.phase !== 'waiting') return false
    this.cancelled.add(id)
    return true
  }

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

  private supervisor(
    command: SupervisorCommand,
    id?: string,
    extra: string[] = [],
    onLine?: (line: string) => void,
  ): Promise<string> {
    return new Promise((resolve, reject) => {
      const child = spawn(this.python, [this.supervisorScript, command, ...(id ? [id] : []), ...extra], {
        cwd: this.root,
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: this.environment(),
      })
      let stdout = ''
      let stderr = ''
      let partial = ''
      const fail = (message: string) => Object.assign(new Error(message), { stderr })
      const timer = setTimeout(() => {
        void this.killTree(child).catch(() => undefined)
        reject(fail(stderr.trim() || `自进化监督器超时：${command}`))
      }, command === 'verify' ? verifyTimeout : 20_000)
      child.stdout?.setEncoding('utf8').on('data', (data: string) => {
        stdout = (stdout + data).slice(-64 * 1024)
        const lines = (partial + data).split('\n')
        partial = (lines.pop() ?? '').slice(-4096)
        for (const line of lines) onLine?.(line.trimEnd())
      })
      child.stderr?.setEncoding('utf8').on('data', (data: string) => {
        stderr = (stderr + data).slice(-16 * 1024)
      })
      child.once('error', (error) => {
        clearTimeout(timer)
        reject(error)
      })
      child.once('close', (code) => {
        clearTimeout(timer)
        if (code === 0) resolve(stdout)
        else reject(fail(stderr.trim() || `自进化监督器失败：${command} (${code})`))
      })
    })
  }

  private report(id: string, phase: RepairPhase, details: Omit<Partial<RepairProgress>, 'id' | 'phase'> = {}) {
    const previous = this.progress.get(id)
    const checks = details.checks ?? (previous?.phase === phase ? previous.checks : undefined)
    if (previous && previous.phase === phase && previous.waitingFor === details.waitingFor &&
      previous.message === details.message && previous.checks === checks) return
    const now = Date.now()
    const next: RepairProgress = {
      id, phase, checks, waitingFor: details.waitingFor, message: details.message,
      startedAt: previous?.startedAt ?? now, updatedAt: now,
    }
    this.progress.delete(id)
    this.progress.set(id, next)
    while (this.progress.size > 20) this.progress.delete(this.progress.keys().next().value!)
    try {
      this.onRepair?.(next)
    } catch (error) {
      log.warn('无法通知工作台自进化进度', String(error))
    }
  }

  /** Only the repair that took the backend down can end its restart window. */
  private signalRestart(
    id: string,
    state: BackendRestartState,
    details: Pick<BackendRestart, 'outcome' | 'message'> = {},
  ) {
    const previous = this.restartWindow?.id === id ? this.restartWindow : undefined
    if (state === 'down' ? previous?.state === 'down' : previous?.state !== 'down') return
    const now = Date.now()
    const next: BackendRestart = {
      id, state, ...details, startedAt: state === 'down' ? now : previous!.startedAt, updatedAt: now,
    }
    this.restartWindow = next
    try {
      this.onRestart?.(next)
    } catch (error) {
      log.warn('无法通知工作台后端重启', String(error))
    }
  }

  start(): Promise<void> {
    return (this.startupTask ??= this.startInitial())
  }

  private async startInitial(): Promise<void> {
    if (!existsSync(this.python)) throw new Error('Python 3.11 环境未安装：uv sync --directory backend')
    if (this.managed) await this.supervisor('recover')
    if (!this.stopping) this.adopt(await this.launch())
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
        YZPT_MCP_BRIDGE_TOKEN: app.isPackaged ? undefined : randomBytes(32).toString('hex'),
        YZPT_MCP_BRIDGE_DESKTOP_PID: app.isPackaged ? undefined : String(process.pid),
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
          const response = await fetch(`${baseUrl}/health?probe_gpu=false`, {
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
    }).catch((error) => log.warn('无法读取待处理的自进化', String(error)))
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
        log.error('自进化未完成', id, String(error))
        // Every path that did not bring a backend back ends the renderer's wait here.
        this.signalRestart(id, 'failed', { message: failureText(error) })
      } finally {
        this.repairs.delete(id)
        this.cancelled.delete(id)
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

  private async prepare(connection: BackendConnection, id: string, path: string): Promise<Preparation> {
    const originDeadline = Date.now() + originTimeout
    let drainDeadline: number | undefined
    while (!this.stopping && !exited(connection.child)) {
      if (this.cancelled.has(id)) throw new RepairCancelled('已取消自进化')
      const response = await this.control(connection, `${path}/prepare`).catch(() => undefined)
      if (response?.ok) {
        const preparation = await response.json().catch(() => undefined) as Preparation | undefined
        if (preparation && typeof preparation === 'object') return preparation
      }
      const problem = response && !response.ok
        ? await response.json().catch(() => undefined) as { code?: string; title?: string } | undefined
        : undefined
      if (response && !response.ok && response.status !== 409)
        throw new Error(problem?.title || `后端拒绝启动自进化 (${response.status})`)
      const waitingFor = problem?.code || 'repair_busy'
      if (waitingFor === 'repair_origin_running') {
        drainDeadline = undefined
        if (Date.now() > originDeadline) throw new Error('发起自进化的回合长时间未结束，自进化未生效')
      } else {
        drainDeadline ??= Date.now() + drainTimeout
        if (Date.now() > drainDeadline)
          throw new Error(`等待空闲超时，自进化未生效：${problem?.title || waitingFor}`)
      }
      this.report(id, 'waiting', { waitingFor })
      await delay(350)
    }
    throw new Error(this.stopping ? '应用正在退出' : '后端已停止，自进化未生效')
  }

  private async repair(id: string) {
    const previous = this.connection!
    const path = `/internal/backend-maintenance/${id}`
    let applyStarted = false
    let committed = false
    let disconnected = false
    let candidate: BackendConnection | undefined
    try {
      this.report(id, 'waiting')
      const expected = await this.prepare(previous, id, path)
      disconnected = true
      this.signalRestart(id, 'down')
      this.report(id, 'applying')
      this.notify(false)
      await this.shutdown(previous)
      if (this.stopping) throw new Error('应用正在退出')
      applyStarted = true
      await this.supervisor('apply', id)
      this.report(id, 'verifying')
      await this.supervisor('verify', id, [], (line) => {
        if (line.startsWith(checksMarker))
          this.report(id, 'verifying', { checks: line.slice(checksMarker.length).split(', ').filter(Boolean) })
      })
      if (this.stopping) throw new Error('应用正在退出')
      this.report(id, 'restarting')
      candidate = await this.launch(id)
      if (candidate.health.repair_id !== id) throw new Error('后端健康检查未确认自进化版本')
      if ('workspace_path' in expected && candidate.health.workspace !== expected.workspace_path)
        throw new Error(`后端未恢复原项目：期望 ${expected.workspace_path ?? '无'}，实际 ${candidate.health.workspace ?? '无'}`)
      if (this.stopping || exited(candidate.child)) throw new Error('后端验证中断')
      // The renderer still holds the previous credentials until commit and adoption are complete.
      const released = await this.control(candidate, `${path}/release`)
      if (!released.ok) throw new Error('后端未解除验证状态')
      await this.supervisor('commit', id)
      committed = true
      this.adopt(candidate)
      this.report(id, 'applied')
      if (!this.stopping) {
        this.signalRestart(id, 'up', { outcome: 'applied' })
        this.notify(true)
      }
      const resumed = await this.control(candidate, `${path}/resume`, 10_000).catch(() => undefined)
      if (!resumed?.ok) log.warn('自进化已生效，但原 Agent 任务未能自动继续', id, resumed?.status)
      log.info('自进化已验证', id)
    } catch (error) {
      const message = failureText(error)
      if (candidate && !committed) {
        try {
          await this.shutdown(candidate)
        } catch (shutdownError) {
          this.report(id, 'rollback_failed', { message: failureText(shutdownError) })
          throw shutdownError
        }
      }
      // Source files must not be rolled back while a candidate could still be running.
      if (applyStarted && error instanceof BackendTerminationError) {
        this.report(id, 'rollback_failed', { message })
        throw error
      }
      if (committed) {
        this.report(id, 'applied', { message })
      } else if (applyStarted) {
        try {
          await this.supervisor('rollback', id, [message])
        } catch (rollbackError) {
          this.report(id, 'rollback_failed', { message: failureText(rollbackError) })
          throw rollbackError
        }
        this.report(id, 'rolled_back', { message })
      } else {
        try {
          await this.supervisor('reject', id, [message])
          this.report(id, 'rejected', { message })
        } finally {
          if (!exited(previous.child)) {
            const response = await this.control(previous, `${path}/release`).catch(() => undefined)
            if (!response?.ok && disconnected && !exited(previous.child))
              throw new Error('自进化暂停状态未解除')
          }
        }
      }
      if (!this.stopping) {
        const outcome = committed ? 'applied' : applyStarted ? 'rolled_back' : 'rejected'
        if (exited(previous.child)) {
          this.adopt(await this.launch())
          this.signalRestart(id, 'up', { outcome, message })
          this.notify(true)
        } else if (disconnected) {
          this.signalRestart(id, 'up', { outcome, message })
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
    await this.startupTask?.catch(() => undefined)
    await this.repairTask
    await this.restartTask
    if (this.connection) await this.shutdown(this.connection)
  }
}
