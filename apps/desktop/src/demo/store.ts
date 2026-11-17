import { defineStore } from 'pinia'
import { computed, nextTick, ref } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import type { WorkbenchMode } from '../workbench/mode'
import { useAgent } from '../stores/agent'
import { useRuns } from '../stores/runs'
import { useAgentic } from '../agentic/workspace'
import { usePhenotypeView } from '../phenotyping/state'
import { confirmAction } from '../app/confirm'
import { dt } from './i18n'

type DemoState = components['schemas']['DemoState']
export type DemoScene = components['schemas']['DemoScene']
export type DemoSceneId = DemoScene['id']
const PREVIOUS_MODE = 'yzpt.demo.previous-mode.v1'

function savedMode(): WorkbenchMode | null {
  try {
    const value = localStorage.getItem(PREVIOUS_MODE)
    return value === 'agentic' || value === 'classic' ? value : null
  } catch {
    return null
  }
}

export const useDemo = defineStore('demo', () => {
  const workbench = useWorkbench(),
    mode = useWorkbenchMode()
  const state = ref<DemoState | null>(null)
  const scene = ref<DemoSceneId>('map')
  const busy = ref(false),
    loading = ref(false)
  const previousMode = ref<WorkbenchMode | null>(savedMode())
  let generation = 0
  const active = computed(
    () => !!state.value?.active && state.value.workspace.path === workbench.workspace.path,
  )
  const available = computed(() => !!state.value?.available)

  function rememberMode(value: WorkbenchMode | null) {
    previousMode.value = value
    try {
      if (value) localStorage.setItem(PREVIOUS_MODE, value)
      else localStorage.removeItem(PREVIOUS_MODE)
    } catch {
      /* View preference only. */
    }
  }
  async function refresh() {
    if (!workbench.connected || busy.value) return
    const current = ++generation
    loading.value = true
    try {
      const value = unwrap(await api().GET('/api/v1/demo'))
      if (current === generation) state.value = value
    } finally {
      if (current === generation) loading.value = false
    }
  }
  function sceneDefinition(id: DemoSceneId) {
    return state.value?.scenes?.find((item) => item.id === id)
  }
  async function fitVisibleMap(plots: boolean): Promise<void> {
    const path = workbench.workspace.path
    const observationId = workbench.observationId
    const current = () =>
      active.value && workbench.workspace.path === path && workbench.observationId === observationId
    const frame = () => new Promise<void>((resolve) => requestAnimationFrame(() => resolve()))
    const mountedDeadline = performance.now() + 4000
    let previous = '',
      stable = 0
    while (performance.now() < mountedDeadline && current()) {
      await frame()
      const host = [...document.querySelectorAll<HTMLElement>('.map-canvas')].find((element) => {
        const bounds = element.getBoundingClientRect()
        return bounds.width > 0 && bounds.height > 0 && element.querySelector('.ol-viewport')
      })
      const bounds = host?.getBoundingClientRect()
      const size = bounds ? `${Math.round(bounds.width)}:${Math.round(bounds.height)}` : ''
      stable = size && size === previous ? stable + 1 : 0
      previous = size
      if (stable >= 2) break
    }
    if (!current()) return
    if (stable < 2) throw new Error(dt('mapUnavailable'))
    // The shared map may finish mounting/teleporting after the document becomes visible.
    // Its rendercomplete mark confirms the fit animation and raster load actually finished.
    const started = performance.now()
    workbench.mapAction(plots ? 'fitPlots' : 'extent', plots ? 'all' : undefined)
    const renderedDeadline = started + 6000
    while (performance.now() < renderedDeadline && current()) {
      await frame()
      const rendered = performance.getEntriesByName('yzpt:map-ready').at(-1)
      if (rendered && rendered.startTime > started) return
    }
    if (current()) throw new Error(dt('mapUnavailable'))
  }
  async function focusRaster(datasetId: string): Promise<boolean> {
    if (!active.value) return false
    const path = workbench.workspace.path
    const rasters = workbench.datasets.filter((dataset) => dataset.data.kind === 'raster')
    if (!rasters.some((dataset) => dataset.id === datasetId))
      throw new Error(dt('evidenceUnavailable'))
    const order =
      Math.max(0, ...rasters.map((dataset) => Number(dataset.data.style?.order || 0))) + 1
    for (const dataset of rasters) {
      if (!active.value || workbench.workspace.path !== path) return false
      const style = {
        ...dataset.data.style,
        visible: dataset.id === datasetId,
        order: dataset.id === datasetId ? order : Number(dataset.data.style?.order || 0),
      }
      unwrap(
        await api().PUT('/api/v1/datasets/{identifier}', {
          params: { path: { identifier: dataset.id } },
          body: { name: dataset.name, style },
        }),
      )
    }
    if (!active.value || workbench.workspace.path !== path) return false
    await workbench.refreshData()
    workbench.datasetId = datasetId
    usePhenotypeView().thematic = null
    workbench.vectorStyle.mode = 'single'
    workbench.vectorStyle.field = 'variety'
    return true
  }
  async function openScene(id: DemoSceneId): Promise<boolean> {
    const target = sceneDefinition(id)
    if (!active.value || !target?.available) return false
    if (target.observation_id && !(await workbench.switchObservation(target.observation_id)))
      return false
    if (target.dataset_id) {
      if (!workbench.datasets.some((dataset) => dataset.id === target.dataset_id))
        await workbench.refreshData()
      if (!workbench.datasets.some((dataset) => dataset.id === target.dataset_id))
        throw new Error(dt('evidenceUnavailable'))
      workbench.datasetId = target.dataset_id
    }
    if (id === 'agentic') {
      const agent = useAgent(),
        runs = useRuns()
      await agent.refresh()
      const run = target.run_id ? runs.runs.find((item) => item.id === target.run_id) : undefined
      if (run) await agent.select(run)
      else if (target.conversation_id) await agent.openConversation(target.conversation_id)
      else throw new Error(dt('evidenceUnavailable'))
      mode.change('agentic')
      useAgentic().show('artifacts')
    } else {
      mode.change('classic')
      await nextTick()
      if (id === 'map' || id === 'plots') {
        if (target.dataset_id) await focusRaster(target.dataset_id)
        if (id === 'plots') {
          workbench.overlays.plots = true
          workbench.overlays.labels = true
          workbench.inspectorFocus = 'plotLayer'
          workbench.selectedIds = []
        }
        workbench.openDocument('map')
        await nextTick()
        await fitVisibleMap(id === 'plots')
      } else {
        const tab =
          id === 'measurements'
            ? 'results'
            : id === 'models'
              ? 'models'
              : id === 'pointcloud'
                ? 'pointcloud'
                : 'rasterRegression'
        const view = usePhenotypeView()
        view.analysisId = ''
        view.show(tab)
        await nextTick()
        if (target.entity_id) view.show(tab, target.entity_id)
        workbench.openDocument('phenotyping')
      }
    }
    scene.value = id
    return true
  }
  async function selectScene(id: DemoSceneId) {
    if (busy.value || !workbench.connected) return false
    busy.value = true
    try {
      return await openScene(id)
    } finally {
      busy.value = false
    }
  }
  async function enter(): Promise<boolean> {
    if (busy.value || !available.value || !workbench.connected) return false
    if (active.value) return selectScene('map')
    const before = mode.mode
    busy.value = true
    generation++
    loading.value = false
    try {
      const changed = await workbench.transitionWorkspace(async () => {
        const value = unwrap(await api().POST('/api/v1/demo/enter'))
        state.value = value
        return value.workspace
      })
      if (!changed) return false
      rememberMode(before)
      await openScene('map')
      return true
    } finally {
      busy.value = false
    }
  }
  async function reset(): Promise<boolean> {
    if (busy.value || !active.value || !workbench.connected) return false
    try {
      await confirmAction(dt('resetConfirm').replace('{name}', state.value!.name), '', {
        type: 'warning',
        danger: true,
        confirmButtonText: dt('reset'),
        cancelButtonText: dt('cancel'),
      })
    } catch {
      return false
    }
    busy.value = true
    generation++
    loading.value = false
    try {
      const changed = await workbench.transitionWorkspace(async () => {
        const value = unwrap(await api().POST('/api/v1/demo/reset'))
        state.value = value
        return value.workspace
      })
      if (!changed) return false
      await openScene('map')
      return true
    } finally {
      busy.value = false
    }
  }
  async function exit(): Promise<boolean> {
    if (busy.value || !active.value || !workbench.connected) return false
    busy.value = true
    generation++
    loading.value = false
    try {
      const changed = await workbench.transitionWorkspace(async () => {
        const value = unwrap(await api().POST('/api/v1/demo/exit'))
        state.value = value
        return value.workspace
      })
      if (!changed) return false
      if (previousMode.value) mode.change(previousMode.value)
      rememberMode(null)
      scene.value = 'map'
      return true
    } finally {
      busy.value = false
    }
  }
  return {
    state,
    scene,
    active,
    available,
    busy,
    loading,
    refresh,
    enter,
    reset,
    exit,
    selectScene,
    focusRaster,
  }
})
