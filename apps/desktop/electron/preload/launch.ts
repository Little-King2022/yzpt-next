import { contextBridge, ipcRenderer } from 'electron'
import type { LaunchProgress } from '../../src/shell/launch'

contextBridge.exposeInMainWorld('yzptLaunch', {
  listen: (update: (progress: LaunchProgress | 'ready') => void) => {
    ipcRenderer.on('launch:progress', (_event, progress) => update(progress))
    ipcRenderer.send('launch:listen')
  },
  painted: () => ipcRenderer.send('launch:painted'),
})
