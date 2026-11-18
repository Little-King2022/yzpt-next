export {}
declare global {
  interface Window {
    yzpt: {
      backend(): Promise<{ baseUrl: string; token: string }>
      dialogs: {
        dropped(file: File): Promise<string>
        open(kind: string, multiple?: boolean): Promise<string[]>
        save(format: string): Promise<string | null>
        recent(path: string): Promise<string>
      }
      shell: {
        artifact(id: string, action: 'open' | 'show' | 'save', scope?: string): Promise<void>
        show(path: string): Promise<void>
        openExternal(url: string): Promise<void>
      }
      app: {
        theme(theme: string): Promise<void>
        chrome(colors: { overlay: string; symbol: string; background: string }): Promise<void>
        onBackendChange(listener: (ready: boolean) => void): () => void
      }
    }
  }
}
