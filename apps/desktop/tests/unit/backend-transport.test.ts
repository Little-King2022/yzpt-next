import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

it('uses the current backend port and token for a surviving client, without retrying a write', async () => {
  const backend = vi
    .fn()
    .mockResolvedValue({ baseUrl: 'http://127.0.0.1:12340', token: 'old-fixture' })
  const fetchMock = vi
    .fn()
    .mockResolvedValue(new Response('{}', { headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('window', { yzpt: { backend } })
  vi.stubGlobal('fetch', fetchMock)
  const { api, connect } = await import('../../src/api/client')
  await connect()
  const survivingClient = api()
  backend.mockResolvedValue({ baseUrl: 'http://127.0.0.1:12341', token: 'current-fixture' })
  await survivingClient.POST('/api/v1/crs:resolve', { body: { crs: 'EPSG:32650' } })
  expect(fetchMock).toHaveBeenCalledTimes(1)
  const request = fetchMock.mock.calls[0][0] as Request
  expect(request.url).toBe('http://127.0.0.1:12341/api/v1/crs:resolve')
  expect(request.headers.get('Authorization')).toBe('Bearer current-fixture')
  expect(await request.json()).toEqual({ crs: 'EPSG:32650' })
})

it('resolves relative thumbnail requests before fetching, avoiding the Vite HTML fallback', async () => {
  vi.stubGlobal('window', {
    yzpt: {
      backend: vi.fn().mockResolvedValue({
        baseUrl: 'http://127.0.0.1:12342',
        token: 'fixture',
      }),
    },
  })
  const fetchMock = vi.fn().mockResolvedValue(new Response(new Uint8Array([137, 80, 78, 71])))
  vi.stubGlobal('fetch', fetchMock)
  const { authorizedFetch } = await import('../../src/api/client')
  await authorizedFetch('/api/v1/datasets/rgb-fixture/thumbnail')
  expect((fetchMock.mock.calls[0][0] as Request).url).toBe(
    'http://127.0.0.1:12342/api/v1/datasets/rgb-fixture/thumbnail',
  )
})

it('rebases absolute tile URLs from an earlier backend without joining two origins', async () => {
  vi.stubGlobal('window', {
    yzpt: {
      backend: vi.fn().mockResolvedValue({ baseUrl: 'http://127.0.0.1:12343', token: 'fixture' }),
    },
  })
  const fetchMock = vi.fn().mockResolvedValue(new Response())
  vi.stubGlobal('fetch', fetchMock)
  const { authorizedFetch, connect } = await import('../../src/api/client')
  await connect()
  await authorizedFetch('http://127.0.0.1:12342/api/v1/tiles/rgb/20/1/2.png?bands=1,2,3')
  expect((fetchMock.mock.calls[0][0] as Request).url).toBe(
    'http://127.0.0.1:12343/api/v1/tiles/rgb/20/1/2.png?bands=1,2,3',
  )
})

it('does not label a cancelled stream or an invalid request as an offline backend', async () => {
  vi.stubGlobal('window', {
    yzpt: {
      backend: vi.fn().mockResolvedValue({ baseUrl: 'http://127.0.0.1:12343', token: 'fixture' }),
    },
  })
  const reason = new Error('stream replaced')
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(reason))
  const { authorizedFetch } = await import('../../src/api/client')
  await expect(
    authorizedFetch('/api/v1/events', { signal: AbortSignal.abort(reason) }),
  ).rejects.toBe(reason)
  await expect(authorizedFetch('/api/v1/settings', { method: 'GET', body: '{}' })).rejects.toThrow(
    TypeError,
  )
})
