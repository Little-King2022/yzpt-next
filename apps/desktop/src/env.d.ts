// SPDX-License-Identifier: AGPL-3.0-only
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
      shell: { show(path: string): Promise<void> }
      app: {
        theme(theme: string): Promise<void>
        onBackendChange(listener: (ready: boolean) => void): () => void
      }
    }
  }
}
