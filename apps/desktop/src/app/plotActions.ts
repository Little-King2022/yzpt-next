// SPDX-License-Identifier: AGPL-3.0-only
import { nextTick } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useWorkbench } from '../stores/workbench'
import { featureKey } from './plotFields'
import { t, format } from './i18n'

/** Delete plots by key through the undo history; works without the map document. */
export async function removePlots(ids: string[]) {
  const store = useWorkbench()
  const keys = new Set(ids)
  if (!keys.size) return
  const count = store.collection.features.filter((feature, index) =>
    keys.has(featureKey(feature, index)),
  ).length
  if (!count) return
  try {
    await ElMessageBox.confirm(
      format('countPlots', count),
      `${t('remove')} ${format('countPlots', count)}`,
      {
        type: 'warning',
        confirmButtonText: t('remove'),
        cancelButtonText: t('cancel'),
        confirmButtonClass: 'el-button--danger',
      },
    )
  } catch {
    return
  }
  const collection = structuredClone(store.collection)
  collection.features = collection.features.filter(
    (feature, index) => !keys.has(featureKey(feature, index)),
  )
  store.selectedIds = []
  store.edited(collection)
}

export function plotCodes(ids: string[]) {
  const store = useWorkbench(),
    keys = new Set(ids)
  return store.collection.features
    .filter((feature, index) => keys.has(featureKey(feature, index)))
    .map((feature) => String(feature.properties?.plot_code || feature.properties?.name || ''))
    .filter(Boolean)
}

export async function copyText(text: string) {
  if (!text) return
  await navigator.clipboard.writeText(text)
  ElMessage.success(t('copied'))
}

/** Show the map and fit it to the selected plots, or to all plots. */
export async function fitPlots(scope: 'selection' | 'all') {
  const store = useWorkbench()
  store.openDocument('map')
  await nextTick()
  store.mapAction('fitPlots', scope)
}
