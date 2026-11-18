import { app, BrowserWindow, dialog, ipcMain, shell, Menu } from 'electron'
import { join } from 'node:path'
import { readFile, copyFile, realpath, stat } from 'node:fs/promises'
import log from 'electron-log/main'
import { Backend } from './backend'

const backend = new Backend()
app.setName('YZPT')
app.setPath('userData', join(app.getPath('appData'), 'YZPT'))
if (!app.isPackaged && process.env.YZPT_USER_DATA)
  app.setPath('userData', process.env.YZPT_USER_DATA)
const selected = new Set<string>()
let window: BrowserWindow | undefined
let exiting = false
log.initialize()
app.setAppUserModelId('org.yzpt.desktop')
if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('second-instance', () => {
    if (window?.isMinimized()) window.restore()
    window?.focus()
  })
  app.whenReady().then(async () => {
    Menu.setApplicationMenu(null)
    try {
      await backend.start()
      window = new BrowserWindow({
        width: 1440,
        height: 940,
        minWidth: 1050,
        minHeight: 680,
        title: '育种表型信息筛选平台',
        titleBarStyle: 'hidden',
        titleBarOverlay: { color: '#eef1ef', symbolColor: '#1c2b26', height: 36 },
        backgroundColor: '#f4f6f5',
        webPreferences: {
          preload: join(import.meta.dirname, '../preload/index.cjs'),
          contextIsolation: true,
          nodeIntegration: false,
          sandbox: true,
        },
      })
      backend.onChange = (ready) => {
        selected.clear()
        window?.webContents.send('backend:changed', ready)
      }
      window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
      window.webContents.on('will-navigate', (event, url) => {
        if (url !== window?.webContents.getURL()) event.preventDefault()
      })
      ipcMain.handle('backend:credentials', () => backend.credentials)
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
        if (kind !== 'directory' && !filters[kind]) throw new Error('Unsupported dialog')
        const result = await dialog.showOpenDialog(window!, {
          properties:
            kind === 'directory'
              ? ['openDirectory', 'createDirectory']
              : multiple
                ? ['openFile', 'multiSelections']
                : ['openFile'],
          filters: filters[kind],
        })
        if (result.canceled) return []
        for (const path of result.filePaths) {
          await backend.grant(path)
          selected.add(path)
        }
        return result.filePaths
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
        selected.add(result.filePath)
        return result.filePath
      })
      ipcMain.handle('dialog:recent', async (_event, path: string) => {
        const settings = JSON.parse(
          await readFile(join(app.getPath('userData'), 'settings.json'), 'utf8'),
        )
        if (!(Array.isArray(settings.recent) && settings.recent.includes(path)))
          throw new Error('路径不存在于最近记录')
        await backend.grant(path)
        selected.add(path)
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
        selected.add(path)
        return path
      })
      ipcMain.handle('shell:show', (_event, path: string) => {
        if (selected.has(path)) shell.showItemInFolder(path)
      })
      ipcMain.handle('shell:artifact', async (_event, id: unknown, action: unknown, scope: unknown) => {
        if (typeof id !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(id) ||
            !['open', 'show', 'save'].includes(String(action))) throw new Error('文档操作无效')
        const response = await fetch(`${backend.credentials.baseUrl}/api/v1/agent/artifacts/${id}/local-file`, {
          headers: { Authorization: `Bearer ${backend.credentials.token}`, 'X-Agent-Scope': scope === 'home' ? 'home' : '' },
        })
        if (!response.ok) throw new Error('文档文件不存在或不可访问')
        const file = await response.json() as { path: string; name: string }
        const path = await realpath(file.path)
        if (!/\.(docx|xlsx|pdf)$/i.test(path) || !(await stat(path)).isFile()) throw new Error('文档格式无效')
        if (action === 'show') shell.showItemInFolder(path)
        else if (action === 'open') {
          const error = await shell.openPath(path)
          if (error) throw new Error('无法打开文档，请检查默认应用')
        } else {
          const result = await dialog.showSaveDialog(window!, { defaultPath: file.name })
          if (result.canceled || !result.filePath) return
          if (result.filePath.toLowerCase() === path.toLowerCase()) return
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
        window?.setTitleBarOverlay({
          color: theme === 'dark' ? '#1a201f' : '#eef1ef',
          symbolColor: theme === 'dark' ? '#e4ebe8' : '#1c2b26',
        })
        window?.setBackgroundColor(theme === 'dark' ? '#151a19' : '#f4f6f5')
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
        window?.setTitleBarOverlay({ color: overlay as string, symbolColor: symbol as string })
        window?.setBackgroundColor(background as string)
      })
      if (process.env.ELECTRON_RENDERER_URL) await window.loadURL(process.env.ELECTRON_RENDERER_URL)
      else await window.loadFile(join(import.meta.dirname, '../renderer/index.html'))
    } catch (error) {
      log.error(error)
      dialog.showErrorBox('启动失败', String(error))
      app.quit()
    }
  })
  app.on('window-all-closed', () => app.quit())
  app.on('before-quit', (event) => {
    if (exiting) return
    event.preventDefault()
    exiting = true
    backend.stop().finally(() => app.quit())
  })
}
