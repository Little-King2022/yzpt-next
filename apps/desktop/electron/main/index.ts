import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  nativeImage,
  Notification,
  shell,
  Tray,
  Menu,
  type BrowserWindowConstructorOptions,
} from 'electron'
import { dirname, join } from 'node:path'
import { readFile, copyFile, realpath, stat, writeFile } from 'node:fs/promises'
import log from 'electron-log/main'
import { Backend } from './backend'
import type { LaunchProgress, LaunchUpdate } from '../../src/shell/launch'

const backend = new Backend()
app.setName('YZPT')
app.setPath('userData', join(app.getPath('appData'), 'YZPT'))
if (!app.isPackaged && process.env.YZPT_USER_DATA)
  app.setPath('userData', process.env.YZPT_USER_DATA)
let window: BrowserWindow | undefined
let launchWindow: BrowserWindow | undefined
let workbenchShown = false
let tray: Tray | undefined
let closeToTray = false
let quittingApp = false
let exiting = false
let developer = false
log.initialize()
const appId = app.isPackaged ? 'org.yzpt.desktop' : 'org.yzpt.desktop.dev'
app.setAppUserModelId(appId)
const showMainWindow = () => {
  // The workbench stays hidden until startup hands over from the launch window.
  if (!workbenchShown) {
    if (launchWindow?.isMinimized()) launchWindow.restore()
    if (launchWindow?.isVisible()) launchWindow.focus()
    return
  }
  if (!window || window.isDestroyed()) return
  if (!window.isVisible()) window.show()
  if (window.isMinimized()) window.restore()
  window.focus()
}
if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('second-instance', () => {
    showMainWindow()
  })
  app.whenReady().then(async () => {
    Menu.setApplicationMenu(null)
    const windowIcon =
      process.platform === 'win32'
        ? join(
            app.isPackaged ? process.resourcesPath : join(app.getAppPath(), 'resources'),
            'app-icon.ico',
          )
        : undefined
    const devTaskbarIcon = app.isPackaged ? undefined : windowIcon
    const createWindow = (options: BrowserWindowConstructorOptions) => {
      const target = new BrowserWindow({
        ...options,
        icon: windowIcon,
        ...(devTaskbarIcon && { show: false }),
      })
      if (devTaskbarIcon) {
        target.setAppDetails({ appId, appIconPath: devTaskbarIcon })
        if (options.show !== false) target.show()
      }
      return target
    }
    let launchProgress: LaunchProgress | 'ready' | undefined
    let launchHandoff: ReturnType<typeof setTimeout> | undefined
    const closeLaunchWindow = () => {
      const splash = launchWindow
      launchWindow = undefined
      splash?.destroy()
    }
    const showWorkbench = () => {
      if (exiting || workbenchShown || !window || window.isDestroyed()) return
      clearTimeout(launchHandoff)
      workbenchShown = true
      window.show()
      window.webContents.setBackgroundThrottling(true)
      closeLaunchWindow()
    }
    const failStartup = (error: unknown) => {
      if (exiting) return
      log.error(error)
      dialog.showErrorBox('启动失败', String(error))
      app.quit()
    }
    try {
      const rendererUrl = process.env.ELECTRON_RENDERER_URL
      const rendererDir = join(import.meta.dirname, '../renderer')
      const splash = createWindow({
        width: 840,
        height: 430,
        title: '作物表型参数解析平台',
        center: true,
        frame: false,
        resizable: false,
        maximizable: false,
        fullscreenable: false,
        show: false,
        backgroundColor: '#fcfdfb',
        webPreferences: {
          preload: join(import.meta.dirname, '../preload/launch.cjs'),
          partition: 'yzpt-launch',
          contextIsolation: true,
          nodeIntegration: false,
          sandbox: true,
        },
      })
      launchWindow = splash
      splash.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
      splash.webContents.on('will-navigate', (event) => event.preventDefault())
      splash.once('ready-to-show', () => {
        if (!exiting && launchWindow === splash) splash.show()
      })
      splash.on('closed', () => {
        if (launchWindow !== splash) return
        launchWindow = undefined
        app.quit()
      })
      const splashRenderer = rendererUrl
        ? splash.loadURL(new URL('launch.html', rendererUrl).href)
        : splash.loadFile(join(rendererDir, 'launch.html'))
      void splashRenderer.catch((error: unknown) => {
        if (launchWindow !== splash) return
        log.warn('无法加载开屏', error)
        closeLaunchWindow()
      })
      window = createWindow({
        width: 1440,
        height: 940,
        minWidth: 1050,
        minHeight: 680,
        show: false,
        title: '作物表型参数解析平台',
        titleBarStyle: 'hidden',
        ...(process.platform === 'darwin' && { trafficLightPosition: { x: 12, y: 10 } }),
        ...(process.platform !== 'darwin' && {
          titleBarOverlay: { color: '#eef1ef', symbolColor: '#1c2b26', height: 36 },
        }),
        backgroundColor: '#f4f6f5',
        webPreferences: {
          preload: join(import.meta.dirname, '../preload/index.cjs'),
          backgroundThrottling: false,
          contextIsolation: true,
          nodeIntegration: false,
          sandbox: true,
        },
      })
      window.webContents.on('render-process-gone', (_event, details) => {
        if (!workbenchShown) failStartup(new Error(`工作台进程已退出（${details.reason}）`))
      })
      window.webContents.on('preload-error', (_event, _path, error) => {
        if (!workbenchShown) failStartup(error)
      })
      ipcMain.on('launch:listen', ({ sender }) => {
        if (sender === launchWindow?.webContents && launchProgress)
          sender.send('launch:progress', launchProgress)
      })
      ipcMain.on('launch:painted', ({ sender }) => {
        if (sender === launchWindow?.webContents && launchProgress === 'ready') showWorkbench()
      })
      ipcMain.handle(
        'launch:restore-draft',
        async ({ sender }, title: string, message: string, restore: string, discard: string) => {
          if (sender !== window?.webContents || workbenchShown || exiting) return null
          if (![title, message, restore, discard].every((text) => typeof text === 'string' && text.length <= 512))
            throw new Error('Invalid startup prompt')
          const options = {
            type: 'question' as const,
            title,
            message,
            buttons: [restore, discard],
            defaultId: 0,
            cancelId: 1,
          }
          const result = launchWindow?.isVisible()
            ? await dialog.showMessageBox(launchWindow, options)
            : await dialog.showMessageBox(options)
          return result.response === 0
        },
      )
      ipcMain.on('launch:update', ({ sender }, update: LaunchUpdate) => {
        if (sender !== window?.webContents || workbenchShown || exiting) return
        if (update === 'unavailable') {
          failStartup(new Error('工作台加载失败'))
          return
        }
        if (update === 'retryable-error') {
          showWorkbench()
          return
        }
        if (launchProgress === 'ready') return
        if (update === 'ready') {
          if (!launchWindow?.isVisible()) {
            showWorkbench()
            return
          }
          launchProgress = 'ready'
          launchWindow.webContents.send('launch:progress', launchProgress)
          // Allow the last progress frame to paint without depending on the splash renderer.
          launchHandoff = setTimeout(showWorkbench, 180)
          return
        }
        if (
          !update ||
          !['connect', 'open', 'close', 'structure', 'observation', 'view'].includes(update.phase) ||
          typeof update.name !== 'string' ||
          !['full', 'system', 'reduced'].includes(update.motion)
        ) return
        launchProgress = { phase: update.phase, name: update.name, motion: update.motion }
        launchWindow?.webContents.send('launch:progress', launchProgress)
      })
      backend.onChange = (ready) => {
        window?.webContents.send('backend:changed', ready)
      }
      backend.onRepair = (progress) => {
        window?.webContents.send('backend:repair', progress)
      }
      backend.onRestart = (restart) => {
        window?.webContents.send('backend:restart', restart)
      }
      ipcMain.handle('backend:repairs', () => backend.repairProgress)
      ipcMain.handle('backend:restart', () => backend.restart ?? null)
      ipcMain.handle('backend:repair-cancel', (_event, id: unknown) =>
        typeof id === 'string' && backend.cancelRepair(id))
      window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
      window.webContents.on('will-navigate', (event, url) => {
        if (url !== window?.webContents.getURL()) event.preventDefault()
      })
      const devShortcuts = (target: BrowserWindow) =>
        target.webContents.on('before-input-event', (event, input) => {
          if (!developer || input.type !== 'keyDown' || input.isAutoRepeat) return
          const key = input.key.toUpperCase()
          const inspect =
            process.platform === 'darwin'
              ? input.code === 'KeyI' && input.meta && input.alt && !input.control && !input.shift
              : key === 'I' && input.control && input.shift && !input.meta && !input.alt
          if (key === 'F12' || inspect) {
            event.preventDefault()
            target.webContents.toggleDevTools()
          }
        })
      devShortcuts(window)
      // Detached developer panel: same renderer and preload, mounted on the #developer route.
      let devWindow: BrowserWindow | undefined
      let devSelection: { tab?: string; runId?: string } = {}
      const sendDetached = () => window?.webContents.send('developer:detached', !!devWindow)
      // Detached system telemetry monitor: frameless draggable HUD window on the #monitor route.
      let monitorWindow: BrowserWindow | undefined
      let monitorBounds: { x?: number; y?: number; width: number; height: number } = {
        width: 452,
        height: 468,
      }
      let monitorAlwaysOnTop = false
      let currentTheme = 'light'
      let monitorInit: {
        tab?: string
        gpuIndex?: number
        gpuLabel?: string
        history?: unknown[]
        alwaysOnTop?: boolean
      } = {}
      const sendMonitorDetached = () =>
        window?.webContents.send('monitor:detached', !!monitorWindow)
      window.on('close', (event) => {
        if (!quittingApp && !exiting && closeToTray && tray) {
          event.preventDefault()
          window?.hide()
        }
      })
      window.on('closed', () => {
        window = undefined
        devWindow?.close()
        monitorWindow?.close()
        if (!workbenchShown) app.quit()
      })
      if (!process.env.ELECTRON_RENDERER_URL || process.env.YZPT_ENABLE_TRAY === '1') {
        try {
          const iconPath =
            windowIcon ??
            join(
              app.isPackaged ? process.resourcesPath : join(app.getAppPath(), 'resources'),
              'app-icon.ico',
            )
          const image = nativeImage.createFromPath(iconPath)
          if (!image.isEmpty()) {
            tray = new Tray(image)
            tray.setToolTip('作物表型参数解析平台')
            tray.setContextMenu(
              Menu.buildFromTemplate([
                { label: '打开主窗口', click: () => showMainWindow() },
                {
                  label: '个人助理',
                  click: () => {
                    showMainWindow()
                    window?.webContents.send('bot:open')
                  },
                },
                { type: 'separator' },
                {
                  label: '退出',
                  click: () => {
                    quittingApp = true
                    app.quit()
                  },
                },
              ]),
            )
            tray.on('click', () => showMainWindow())
            tray.on('double-click', () => showMainWindow())
          }
        } catch (trayErr) {
          log.warn('System tray initialization skipped:', trayErr)
        }
      }
      const openMonitorWindow = async () => {
        if (monitorWindow) {
          if (monitorWindow.isMinimized()) monitorWindow.restore()
          monitorWindow.focus()
          monitorWindow.webContents.send('monitor:select', {
            tab: monitorInit.tab,
            gpuIndex: monitorInit.gpuIndex,
            gpuLabel: monitorInit.gpuLabel,
          })
          return
        }
        const target = createWindow({
          width: monitorBounds.width,
          height: monitorBounds.height,
          ...(typeof monitorBounds.x === 'number' && typeof monitorBounds.y === 'number'
            ? { x: monitorBounds.x, y: monitorBounds.y }
            : {}),
          minWidth: 380,
          minHeight: 340,
          maxWidth: 680,
          maxHeight: 740,
          title: '系统监控 — 作物表型参数解析平台',
          frame: false,
          maximizable: false,
          alwaysOnTop: monitorAlwaysOnTop,
          backgroundColor: currentTheme === 'dark' ? '#1a1e23' : '#ffffff',
          autoHideMenuBar: true,
          webPreferences: {
            preload: join(import.meta.dirname, '../preload/index.cjs'),
            contextIsolation: true,
            nodeIntegration: false,
            sandbox: true,
          },
        })
        monitorWindow = target
        target.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
        target.webContents.on('will-navigate', (event) => event.preventDefault())
        devShortcuts(target)
        const saveBounds = () => {
          if (!target.isDestroyed()) monitorBounds = target.getBounds()
        }
        target.on('moved', saveBounds)
        target.on('resized', saveBounds)
        target.on('closed', () => {
          monitorWindow = undefined
          sendMonitorDetached()
        })
        sendMonitorDetached()
        if (process.env.ELECTRON_RENDERER_URL)
          await target.loadURL(`${process.env.ELECTRON_RENDERER_URL}#monitor`)
        else
          await target.loadFile(join(import.meta.dirname, '../renderer/index.html'), {
            hash: 'monitor',
          })
      }
      ipcMain.handle('monitor:open', async (_event, payload: unknown) => {
        const value = (payload && typeof payload === 'object' ? payload : {}) as Record<
          string,
          unknown
        >
        const validTabs = new Set(['overview', 'cpu', 'memory', 'gpu'])
        monitorInit = {
          tab:
            typeof value.tab === 'string' && validTabs.has(value.tab) ? value.tab : 'overview',
          gpuIndex:
            typeof value.gpuIndex === 'number' && Number.isInteger(value.gpuIndex)
              ? Math.max(0, value.gpuIndex)
              : 0,
          gpuLabel: typeof value.gpuLabel === 'string' ? value.gpuLabel.slice(0, 120) : 'CPU',
          history: Array.isArray(value.history) ? value.history.slice(-60) : [],
          alwaysOnTop: monitorAlwaysOnTop,
        }
        await openMonitorWindow()
        return true
      })
      ipcMain.handle('monitor:takeInit', () => {
        const value = { ...monitorInit, alwaysOnTop: monitorAlwaysOnTop }
        monitorInit = { tab: monitorInit.tab, gpuIndex: monitorInit.gpuIndex, gpuLabel: monitorInit.gpuLabel }
        return value
      })
      ipcMain.handle('monitor:close', () => {
        monitorWindow?.close()
      })
      ipcMain.handle('monitor:alwaysOnTop', (_event, enabled: unknown) => {
        monitorAlwaysOnTop = enabled === true
        monitorWindow?.setAlwaysOnTop(monitorAlwaysOnTop, 'floating')
        return monitorAlwaysOnTop
      })
      ipcMain.handle('monitor:detached', () => !!monitorWindow)
      const openDevWindow = async () => {
        if (devWindow) {
          if (devWindow.isMinimized()) devWindow.restore()
          devWindow.focus()
          devWindow.webContents.send('developer:select', devSelection)
          return
        }
        const target = createWindow({
          width: 1280,
          height: 820,
          minWidth: 720,
          minHeight: 480,
          title: '开发者 — 作物表型参数解析平台',
          backgroundColor: '#f4f6f5',
          autoHideMenuBar: true,
          webPreferences: {
            preload: join(import.meta.dirname, '../preload/index.cjs'),
            contextIsolation: true,
            nodeIntegration: false,
            sandbox: true,
          },
        })
        devWindow = target
        target.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
        target.webContents.on('will-navigate', (event) => event.preventDefault())
        devShortcuts(target)
        target.on('closed', () => {
          devWindow = undefined
          sendDetached()
        })
        sendDetached()
        if (process.env.ELECTRON_RENDERER_URL)
          await target.loadURL(`${process.env.ELECTRON_RENDERER_URL}#developer`)
        else
          await target.loadFile(join(import.meta.dirname, '../renderer/index.html'), {
            hash: 'developer',
          })
      }
      ipcMain.handle('dev:window', async (_event, selection: unknown) => {
        if (!developer) return false
        const value = (selection && typeof selection === 'object' ? selection : {}) as Record<
          string,
          unknown
        >
        devSelection = {
          tab: typeof value.tab === 'string' ? value.tab : undefined,
          runId: typeof value.runId === 'string' ? value.runId.slice(0, 200) : undefined,
        }
        await openDevWindow()
        return true
      })
      ipcMain.handle('dev:takeSelection', () => {
        const value = devSelection
        devSelection = {}
        return value
      })
      ipcMain.handle('dev:detached', () => !!devWindow)
      ipcMain.handle('dev:mode', (_event, enabled: unknown) => {
        developer = enabled === true
        if (!developer) {
          window?.webContents.closeDevTools()
          devWindow?.close()
        }
      })
      ipcMain.handle('dev:tools', () => {
        if (!developer || !window) return false
        const contents = window.webContents
        if (contents.isDevToolsOpened()) contents.closeDevTools()
        else contents.openDevTools({ mode: 'detach' })
        return contents.isDevToolsOpened()
      })
      const logDirectories = () => {
        const main = log.transports.file.getFile().path
        return {
          main,
          mainDirectory: dirname(main),
          backendDirectory: join(app.getPath('userData'), 'logs'),
        }
      }
      ipcMain.handle('dev:mainLog', async (_event, limit: unknown) => {
        if (!developer) return { lines: [], file: '' }
        const count = Math.min(Math.max(Number(limit) || 200, 1), 5000)
        const { main } = logDirectories()
        let text = ''
        try {
          const content = await readFile(main)
          // Tail by bytes first so a long-lived log never loads entirely.
          const start = Math.max(0, content.length - count * 400)
          text = content.subarray(start).toString('utf8')
          if (start > 0) text = text.slice(text.indexOf('\n') + 1)
        } catch {
          /* No main-process log has been written yet. */
        }
        const lines = text
          .split(/\r?\n/)
          .filter(Boolean)
          .slice(-count)
          .map((line) => `${line}\n`)
        return { lines, file: main }
      })
      ipcMain.handle('dev:openLogs', async (_event, which: unknown) => {
        if (!developer) return
        const paths = logDirectories()
        const error = await shell.openPath(
          which === 'main' ? paths.mainDirectory : paths.backendDirectory,
        )
        if (error) throw new Error('无法打开日志目录')
      })
      ipcMain.handle('dev:info', () => {
        if (!developer) return null
        const paths = logDirectories()
        return {
          app: app.getVersion(),
          electron: process.versions.electron,
          chrome: process.versions.chrome,
          node: process.versions.node,
          platform: `${process.platform} ${process.arch}`,
          packaged: app.isPackaged,
          userData: app.getPath('userData'),
          mainLog: paths.main,
          backendLogs: paths.backendDirectory,
          backendUrl: backend.credentials.baseUrl,
          backendPid: backend.child?.pid ?? null,
        }
      })
      const filters: Record<string, { name: string; extensions: string[] }[]> = {
        raster: [{ name: 'GeoTIFF / IMG', extensions: ['tif', 'tiff', 'img', 'png', 'jpg'] }],
        vector: [{ name: 'Vector', extensions: ['shp', 'gpkg', 'geojson', 'json'] }],
        table: [{ name: 'CSV / TSV', extensions: ['csv', 'tsv', 'xlsx'] }],
        pointcloud: [{ name: 'Point cloud', extensions: ['txt', 'xyz', 'las', 'laz'] }],
        model: [{ name: 'ONNX', extensions: ['onnx'] }],
        attachment: [
          {
            name: 'Attachments',
            extensions: [
              'png',
              'jpg',
              'jpeg',
              'webp',
              'gif',
              'bmp',
              'tif',
              'tiff',
              'img',
              'pdf',
              'geojson',
              'json',
              'shp',
              'gpkg',
              'kml',
              'csv',
              'tsv',
              'xlsx',
              'xls',
              'docx',
              'pptx',
              'txt',
              'md',
              'log',
              'xml',
              'yaml',
              'yml',
              'ini',
              'toml',
              'wav',
              'mp3',
              'm4a',
              'webm',
              'ogg',
              'mp4',
              'mov',
            ],
          },
        ],
      }
      ipcMain.handle('dialog:open', async (_event, kind: string, multiple = false) => {
        if (!['directory', 'source-directory'].includes(kind) && !filters[kind])
          throw new Error('Unsupported dialog')
        const directory = kind === 'directory' || kind === 'source-directory'
        const result = await dialog.showOpenDialog(window!, {
          properties:
            directory
              ? ['openDirectory', 'createDirectory']
              : multiple
                ? ['openFile', 'multiSelections']
                : ['openFile'],
          filters: filters[kind],
        })
        if (result.canceled) return []
        for (const path of result.filePaths)
          await backend.grant(path, kind === 'source-directory' ? 'source' : 'selected')
        return result.filePaths
      })
      ipcMain.handle('dialog:authorizeDirectory', async (_event, path: unknown) => {
        if (typeof path !== 'string' || !path.trim() || path.length > 32_768)
          throw new Error('数据目录无效')
        const entered = path.trim()
        const candidate = entered.startsWith('"') && entered.endsWith('"')
          ? entered.slice(1, -1)
          : entered
        try {
          const resolved = await realpath(candidate)
          if (!(await stat(resolved)).isDirectory()) throw new Error('请选择数据目录')
          await backend.grant(resolved, 'source')
          return resolved
        } catch (error) {
          if (error instanceof Error && error.message === '请选择数据目录') throw error
          throw new Error('数据目录不存在或无法访问')
        }
      })
      ipcMain.handle('dialog:save', async (_event, format: string) => {
        const extensions: Record<string, string> = {
          tif: 'tif',
          GeoJSON: 'geojson',
          GPKG: 'gpkg',
          'ESRI Shapefile': 'shp',
        }
        if (!extensions[format]) throw new Error('Unsupported format')
        const result = await dialog.showSaveDialog(window!, {
          filters: [{ name: format, extensions: [extensions[format]] }],
        })
        if (!result.filePath || result.canceled) return null
        await backend.grant(result.filePath)
        return result.filePath
      })
      ipcMain.handle('history:save', async (_event, json: unknown) => {
        if (typeof json !== 'string' || Buffer.byteLength(json) > 20 * 1024 * 1024)
          throw new Error('历史归档超过 20 MB')
        const result = await dialog.showSaveDialog(window!, {
          defaultPath: 'YZPT-对话历史.json',
          filters: [{ name: 'YZPT 对话历史', extensions: ['json'] }],
        })
        if (result.canceled || !result.filePath) return false
        await writeFile(result.filePath, json, 'utf8')
        return true
      })
      ipcMain.handle('dialog:recent', async (_event, path: string) => {
        const settings = JSON.parse(
          await readFile(join(app.getPath('userData'), 'settings.json'), 'utf8'),
        )
        if (!(Array.isArray(settings.recent) && settings.recent.includes(path)))
          throw new Error('路径不存在于最近记录')
        await backend.grant(path)
        return path
      })
      ipcMain.handle('dialog:dropped', async (_event, path: string) => {
        if (
          typeof path !== 'string' ||
          !/\.(tiff?|img|png|jpe?g|webp|gif|bmp|pdf|docx|csv|tsv|xlsx?|las|laz|txt|md|log|json|xml|ya?ml|ini|toml|xyz|gpkg|kml|shp|geojson|wav|mp3|m4a|webm|ogg|mp4|mov)$/i.test(
            path,
          )
        )
          throw new Error('文件格式不受支持')
        await backend.grant(path)
        return path
      })
      ipcMain.handle('shell:showResult', async (_event, workspacePath: unknown, reference: unknown) => {
        if (typeof workspacePath !== 'string' || typeof reference !== 'string' || !reference) {
          throw new Error('成果文件路径无效')
        }
        const query = new URLSearchParams({ workspace_path: workspacePath, path: reference })
        const response = await fetch(
          `${backend.credentials.baseUrl}/api/v1/workspace/result-file?${query}`,
          { headers: { Authorization: `Bearer ${backend.credentials.token}` } },
        )
        if (response.status === 409) throw new Error('项目已切换')
        if (!response.ok) throw new Error('成果文件不存在或不可访问')
        const file = (await response.json()) as { path: string }
        shell.showItemInFolder(file.path)
      })
      ipcMain.handle('shell:artifact', async (_event, id: unknown, action: unknown, scope: unknown) => {
        if (typeof id !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(id) ||
            !['open', 'show', 'save'].includes(String(action))) throw new Error('文档操作无效')
        const response = await fetch(`${backend.credentials.baseUrl}/api/v1/agent/artifacts/${id}/local-file`, {
          headers: { Authorization: `Bearer ${backend.credentials.token}`, 'X-Agent-Scope': scope === 'home' || scope === 'modelops' ? scope : '' },
        })
        if (!response.ok) throw new Error('文档文件不存在或不可访问')
        const file = await response.json() as { path: string; name: string }
        const path = await realpath(file.path)
        if (
          !/\.(docx|xlsx|pdf|png|jpe?g|webp|gif|csv|tsv|json|geojson|md|txt|zip)$/i.test(path) ||
          !(await stat(path)).isFile()
        )
          throw new Error('产物格式无效')
        if (action === 'show') shell.showItemInFolder(path)
        else if (action === 'open') {
          const error = await shell.openPath(path)
          if (error) throw new Error('无法打开文档，请检查默认应用')
        } else {
          const result = await dialog.showSaveDialog(window!, { defaultPath: file.name })
          if (result.canceled || !result.filePath) return
          const source = await stat(path, { bigint: true })
          const destination = await stat(result.filePath, { bigint: true }).catch(
            (error: NodeJS.ErrnoException) => {
              if (error.code !== 'ENOENT') throw error
              return null
            },
          )
          if (destination && source.dev === destination.dev && source.ino === destination.ino) return
          await copyFile(path, result.filePath)
        }
      })
      ipcMain.handle('shell:external', async (_event, value: unknown) => {
        if (typeof value !== 'string' || value.length > 8192) return
        const url = new URL(value)
        if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return
        await shell.openExternal(url.href)
      })
      ipcMain.handle('app:theme', (_event, theme: string) => {
        if (!['light', 'dark'].includes(theme)) return
        currentTheme = theme
        if (process.platform !== 'darwin')
          window?.setTitleBarOverlay({
            color: theme === 'dark' ? '#1a201f' : '#eef1ef',
            symbolColor: theme === 'dark' ? '#e4ebe8' : '#1c2b26',
          })
        window?.setBackgroundColor(theme === 'dark' ? '#151a19' : '#f4f6f5')
        monitorWindow?.setBackgroundColor(theme === 'dark' ? '#1a1e23' : '#ffffff')
        monitorWindow?.webContents.send('monitor:theme', theme)
      })
      ipcMain.handle('app:chrome', (_event, colors: unknown) => {
        const hex = /^#[0-9a-f]{6}$/i
        if (!colors || typeof colors !== 'object') return
        const { overlay, symbol, background } = colors as Record<string, unknown>
        if (
          ![overlay, symbol, background].every(
            (value) => typeof value === 'string' && hex.test(value),
          )
        )
          return
        if (process.platform !== 'darwin')
          window?.setTitleBarOverlay({ color: overlay as string, symbolColor: symbol as string })
        window?.setBackgroundColor(background as string)
      })
      // Whole-window zoom; the overlay grows with the in-page title bar so window controls line up.
      ipcMain.handle('app:zoom', (event, factor: unknown) => {
        if (typeof factor !== 'number' || !Number.isFinite(factor)) return
        const zoom = Math.min(2, Math.max(0.5, factor))
        event.sender.setZoomFactor(zoom)
        if (event.sender !== window?.webContents) return
        if (process.platform === 'darwin')
          window?.setWindowButtonPosition({ x: 12, y: Math.round(10 + (36 * zoom - 36) / 2) })
        else window?.setTitleBarOverlay({ height: Math.round(36 * zoom) })
      })
      ipcMain.handle('app:closeToTray', (_event, enabled: unknown) => {
        closeToTray = enabled === true
        return closeToTray
      })
      ipcMain.handle('app:notify', (_event, payload: unknown) => {
        if (!payload || typeof payload !== 'object' || !Notification.isSupported()) return false
        const { title, body } = payload as Record<string, unknown>
        if (typeof title !== 'string' || !title.trim()) return false
        const notification = new Notification({
          title: title.slice(0, 120),
          body: typeof body === 'string' ? body.slice(0, 280) : '',
          ...(windowIcon ? { icon: windowIcon } : {}),
        })
        notification.on('click', () => {
          showMainWindow()
          window?.webContents.send('bot:open')
        })
        notification.show()
        return true
      })
      const startup = backend.start()
      ipcMain.handle('backend:credentials', async () => {
        await startup
        return backend.credentials
      })
      const renderer = rendererUrl
        ? window.loadURL(rendererUrl)
        : window.loadFile(join(rendererDir, 'index.html'))
      await Promise.all([
        startup,
        renderer.catch((error: NodeJS.ErrnoException) => {
          // Reloading during startup can supersede the initial navigation.
          if (error.code !== 'ERR_ABORTED') throw error
        }),
      ])
    } catch (error) {
      failStartup(error)
    }
  })
  app.on('window-all-closed', () => {
    if (!closeToTray || !tray || quittingApp) app.quit()
  })
  app.on('before-quit', (event) => {
    quittingApp = true
    tray?.destroy()
    tray = undefined
    if (exiting) return
    event.preventDefault()
    exiting = true
    backend.stop().catch((error) => log.error(error)).finally(() => app.quit())
  })
}
