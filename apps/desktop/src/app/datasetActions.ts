import { api, ensureOk } from '../api/client'

/** Show a dataset in the system file manager; the backend resolves the path inside the project. */
export async function revealDataset(identifier: string) {
  ensureOk(
    await api().POST('/api/v1/datasets/{identifier}:reveal', {
      params: { path: { identifier } },
    }),
  )
}
