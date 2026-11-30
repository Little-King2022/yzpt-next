export {}
declare global {
  interface DeveloperSelection {
    tab?: string
    runId?: string
  }
  interface DeveloperInfo {
    app: string
    electron: string
    chrome: string
    node: string
    platform: string
    packaged: boolean
    userData: string
    mainLog: string
    backendLogs: string
    backendUrl: string
    backendPid: number | null
  }
  interface Window {
    yzpt: {
      backend(): Promise<{ baseUrl: string; token: string }>
      dialogs: {
        dropped(file: File): Promise<string>
        open(kind: string, multiple?: boolean): Promise<string[]>
        authorizeDirectory(path: string): Promise<string>
        save(format: string): Promise<string | null>
        recent(path: string): Promise<string>
      }
      history: {
        save(json: string): Promise<boolean>
      }
      shell: {
        artifact(id: string, action: 'open' | 'show' | 'save', scope?: string): Promise<void>
        showResult(workspacePath: string, reference: string): Promise<void>
        openExternal(url: string): Promise<void>
      }
      dev?: {
        setMode(enabled: boolean): Promise<void>
        toggleTools(): Promise<boolean>
        mainLog(limit: number): Promise<{ lines: string[]; file: string }>
        openLogs(which: 'main' | 'backend'): Promise<void>
        info(): Promise<DeveloperInfo | null>
        openWindow(selection: DeveloperSelection): Promise<boolean>
        takeSelection(): Promise<DeveloperSelection>
        detached(): Promise<boolean>
        onDetached(listener: (open: boolean) => void): () => void
        onSelect(listener: (selection: DeveloperSelection) => void): () => void
      }
      monitor?: {
        openWindow(init: {
          tab?: string
          gpuIndex?: number
          gpuLabel?: string
          history?: unknown[]
        }): Promise<boolean>
        takeInit(): Promise<{
          tab?: string
          gpuIndex?: number
          gpuLabel?: string
          history?: unknown[]
          alwaysOnTop?: boolean
        }>
        closeWindow(): Promise<void>
        setAlwaysOnTop(enabled: boolean): Promise<boolean>
        detached(): Promise<boolean>
        onDetached(listener: (open: boolean) => void): () => void
        onSelect(
          listener: (selection: { tab?: string; gpuIndex?: number; gpuLabel?: string }) => void,
        ): () => void
        onThemeChange(listener: (theme: string) => void): () => void
      }
      app: {
        platform: string
        theme(theme: string): Promise<void>
        chrome(colors: { overlay: string; symbol: string; background: string }): Promise<void>
        zoom?(factor: number): Promise<void>
        setCloseToTray?(enabled: boolean): Promise<boolean>
        notify?(payload: { title: string; body?: string }): Promise<boolean>
        onOpenBot?(listener: () => void): () => void
        onBackendChange(listener: (ready: boolean) => void): () => void
      }
    }
  }
}
