import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { LaunchUpdate } from '../../src/shell/launch'
contextBridge.exposeInMainWorld('yzpt', {
  backend: () => ipcRenderer.invoke('backend:credentials'),
  dialogs: {
    dropped: (file: File) => {
      const path = webUtils.getPathForFile(file)
      if (!path) return Promise.resolve('')
      return ipcRenderer.invoke('dialog:dropped', path)
    },
    open: (kind: string, multiple = false) => ipcRenderer.invoke('dialog:open', kind, multiple),
    authorizeDirectory: (path: string) => ipcRenderer.invoke('dialog:authorizeDirectory', path),
    save: (format: string) => ipcRenderer.invoke('dialog:save', format),
    recent: (path: string) => ipcRenderer.invoke('dialog:recent', path),
  },
  history: {
    save: (json: string) => ipcRenderer.invoke('history:save', json),
  },
  shell: {
    artifact: (id: string, action: 'open' | 'show' | 'save', scope?: string) =>
      ipcRenderer.invoke('shell:artifact', id, action, scope),
    showResult: (workspacePath: string, reference: string) =>
      ipcRenderer.invoke('shell:showResult', workspacePath, reference),
    openExternal: (url: string) => ipcRenderer.invoke('shell:external', url),
  },
  dev: {
    setMode: (enabled: boolean) => ipcRenderer.invoke('dev:mode', enabled),
    toggleTools: () => ipcRenderer.invoke('dev:tools'),
    mainLog: (limit: number) => ipcRenderer.invoke('dev:mainLog', limit),
    openLogs: (which: 'main' | 'backend') => ipcRenderer.invoke('dev:openLogs', which),
    info: () => ipcRenderer.invoke('dev:info'),
    openWindow: (selection: { tab?: string; runId?: string }) =>
      ipcRenderer.invoke('dev:window', selection),
    takeSelection: () => ipcRenderer.invoke('dev:takeSelection'),
    detached: () => ipcRenderer.invoke('dev:detached'),
    onDetached: (listener: (open: boolean) => void) => {
      const callback = (_event: unknown, open: boolean) => listener(open)
      ipcRenderer.on('developer:detached', callback)
      return () => ipcRenderer.removeListener('developer:detached', callback)
    },
    onSelect: (listener: (selection: { tab?: string; runId?: string }) => void) => {
      const callback = (_event: unknown, selection: { tab?: string; runId?: string }) =>
        listener(selection)
      ipcRenderer.on('developer:select', callback)
      return () => ipcRenderer.removeListener('developer:select', callback)
    },
  },
  monitor: {
    openWindow: (init: {
      tab?: string
      gpuIndex?: number
      gpuLabel?: string
      history?: unknown[]
    }) => ipcRenderer.invoke('monitor:open', init),
    takeInit: () => ipcRenderer.invoke('monitor:takeInit'),
    closeWindow: () => ipcRenderer.invoke('monitor:close'),
    setAlwaysOnTop: (enabled: boolean) => ipcRenderer.invoke('monitor:alwaysOnTop', enabled),
    detached: () => ipcRenderer.invoke('monitor:detached'),
    onDetached: (listener: (open: boolean) => void) => {
      const callback = (_event: unknown, open: boolean) => listener(open)
      ipcRenderer.on('monitor:detached', callback)
      return () => ipcRenderer.removeListener('monitor:detached', callback)
    },
    onSelect: (
      listener: (selection: { tab?: string; gpuIndex?: number; gpuLabel?: string }) => void,
    ) => {
      const callback = (
        _event: unknown,
        selection: { tab?: string; gpuIndex?: number; gpuLabel?: string },
      ) => listener(selection)
      ipcRenderer.on('monitor:select', callback)
      return () => ipcRenderer.removeListener('monitor:select', callback)
    },
    onThemeChange: (listener: (theme: string) => void) => {
      const callback = (_event: unknown, theme: string) => listener(theme)
      ipcRenderer.on('monitor:theme', callback)
      return () => ipcRenderer.removeListener('monitor:theme', callback)
    },
  },
  app: {
    platform: process.platform,
    reportLaunch: (update: LaunchUpdate) => ipcRenderer.send('launch:update', update),
    restoreStartupDraft: (title: string, message: string, restore: string, discard: string) =>
      ipcRenderer.invoke('launch:restore-draft', title, message, restore, discard),
    theme: (theme: string) => ipcRenderer.invoke('app:theme', theme),
    chrome: (colors: { overlay: string; symbol: string; background: string }) =>
      ipcRenderer.invoke('app:chrome', colors),
    zoom: (factor: number) => ipcRenderer.invoke('app:zoom', factor),
    setCloseToTray: (enabled: boolean) => ipcRenderer.invoke('app:closeToTray', enabled),
    notify: (payload: { title: string; body?: string }) => ipcRenderer.invoke('app:notify', payload),
    onOpenBot: (listener: () => void) => {
      const callback = () => listener()
      ipcRenderer.on('bot:open', callback)
      return () => ipcRenderer.removeListener('bot:open', callback)
    },
    onBackendChange: (listener: (ready: boolean) => void) => {
      const callback = (_event: unknown, ready: boolean) => listener(ready)
      ipcRenderer.on('backend:changed', callback)
      return () => ipcRenderer.removeListener('backend:changed', callback)
    },
    repairs: () => ipcRenderer.invoke('backend:repairs'),
    cancelRepair: (id: string) => ipcRenderer.invoke('backend:repair-cancel', id),
    onRepair: (listener: (progress: unknown) => void) => {
      const callback = (_event: unknown, progress: unknown) => listener(progress)
      ipcRenderer.on('backend:repair', callback)
      return () => ipcRenderer.removeListener('backend:repair', callback)
    },
    restart: () => ipcRenderer.invoke('backend:restart'),
    onRestart: (listener: (restart: unknown) => void) => {
      const callback = (_event: unknown, restart: unknown) => listener(restart)
      ipcRenderer.on('backend:restart', callback)
      return () => ipcRenderer.removeListener('backend:restart', callback)
    },
  },
})
