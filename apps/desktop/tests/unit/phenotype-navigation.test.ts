import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import { usePhenotypeView } from '../../src/phenotyping/state'

const workbench = reactive({ workspace: { path: '' } })
vi.mock('../../src/stores/workbench', () => ({ useWorkbench: () => workbench }))

let pinia = createPinia()
let saved: Map<string, string>
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  saved = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => saved.get(key) ?? null,
    setItem: (key: string, value: string) => { saved.set(key, value) },
  })
})
afterEach(() => {
  disposePinia(pinia)
  vi.unstubAllGlobals()
})

describe('phenotype navigation preference', () => {
  it('restores the collapsed navigation after recreating the workspace UI', () => {
    const view = usePhenotypeView()
    expect(view.navigationCollapsed).toBe(false)
    view.navigationCollapsed = true
    expect(saved.get('yzpt.phenotype.navigationCollapsed.v1')).toBe('1')
    disposePinia(pinia)
    pinia = createPinia()
    setActivePinia(pinia)
    expect(usePhenotypeView().navigationCollapsed).toBe(true)
  })

  it('preserves the navigation preference when switching projects', () => {
    const view = usePhenotypeView()
    view.navigationCollapsed = true
    view.show('results')
    workbench.workspace = { path: 'another-project' }
    expect(view.tab).toBe('measure')
    expect(view.navigationCollapsed).toBe(true)
  })

  it('keeps navigation usable when preference storage is unavailable', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('storage unavailable') },
      setItem: () => { throw new Error('storage unavailable') },
    })
    const view = usePhenotypeView()
    expect(view.navigationCollapsed).toBe(false)
    view.navigationCollapsed = true
    view.show('results')
    expect(view.navigationCollapsed).toBe(true)
    expect(view.tab).toBe('results')
  })
})
