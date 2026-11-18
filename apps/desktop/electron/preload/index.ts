import { contextBridge, ipcRenderer, webUtils } from 'electron'
contextBridge.exposeInMainWorld('yzpt', {
  backend: () => ipcRenderer.invoke('backend:credentials'),
  dialogs: {
    dropped: (file: File) => {
      const path = webUtils.getPathForFile(file)
      if (!path) return Promise.resolve('')
      return ipcRenderer.invoke('dialog:dropped', path)
    },
    open: (kind: string, multiple = false) => ipcRenderer.invoke('dialog:open', kind, multiple),
    save: (format: string) => ipcRenderer.invoke('dialog:save', format),
    recent: (path: string) => ipcRenderer.invoke('dialog:recent', path),
  },
  shell: {
    artifact: (id: string, action: 'open' | 'show' | 'save', scope?: string) =>
      ipcRenderer.invoke('shell:artifact', id, action, scope),
    show: (path: string) => ipcRenderer.invoke('shell:show', path),
    openExternal: (url: string) => ipcRenderer.invoke('shell:external', url),
  },
  app: {
    theme: (theme: string) => ipcRenderer.invoke('app:theme', theme),
    chrome: (colors: { overlay: string; symbol: string; background: string }) =>
      ipcRenderer.invoke('app:chrome', colors),
    onBackendChange: (listener: (ready: boolean) => void) => {
      const callback = (_event: unknown, ready: boolean) => listener(ready)
      ipcRenderer.on('backend:changed', callback)
      return () => ipcRenderer.removeListener('backend:changed', callback)
    },
  },
})
