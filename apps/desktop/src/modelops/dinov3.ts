import type { components } from '../api/schema'

export const dinoBackbones = [
  { value: 'facebook/dinov3-vits16-pretrain-lvd1689m', label: 'ViT-S/16 · LVD-1689M' },
  { value: 'facebook/dinov3-vitb16-pretrain-lvd1689m', label: 'ViT-B/16 · LVD-1689M' },
  { value: 'facebook/dinov3-vitl16-pretrain-lvd1689m', label: 'ViT-L/16 · LVD-1689M' },
  { value: 'facebook/dinov3-vitl16-pretrain-sat493m', label: 'ViT-L/16 · SAT-493M' },
]

export type DinoSelection = {
  repo: string
  imgsz: number
  revision?: string
  source?: components['schemas']['DinoBase']['source']
}

export async function checkDinoCacheFirst<T>(
  submit: (cachedOnly: boolean) => Promise<T>,
  confirmDownload: () => Promise<unknown>,
): Promise<T | undefined> {
  try {
    return await submit(true)
  } catch (error) {
    if (!(error instanceof Error) || !('code' in error) || error.code !== 'hub_download_required')
      throw error
  }
  try {
    await confirmDownload()
  } catch {
    return undefined
  }
  return submit(false)
}
