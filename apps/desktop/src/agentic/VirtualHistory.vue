<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type ComponentPublicInstance } from 'vue'
import type { AgentRun } from '../stores/agent'
import { HistoryHeights } from './historyWindow'

const props = defineProps<{ runs: AgentRun[]; host?: HTMLElement; scopeKey: string; following: boolean }>()
const emit = defineEmits<{ range: [ids: string[]] }>()
const root = ref<HTMLElement>()
const start = ref(0), end = ref(3), revision = ref(0)
const tailSlack = ref(0)
const heights = new HistoryHeights()
const rows = new Map<string, HTMLElement>()
let observer: ResizeObserver | undefined
let frame = 0
let measureFrame = 0
const pendingMeasurements = new Set<HTMLElement>()
let disposed = false
let selectionFrozen = false
let modalObserver: MutationObserver | undefined
let anchor: { node: Element; top: number; scrollTop: number } | undefined
let positioning = 0
const visible = computed(() => props.runs.slice(start.value, end.value))
const before = computed(() => { void revision.value; return heights.offset(start.value) })
const after = computed(() => { void revision.value; return Math.max(0, heights.total - heights.offset(end.value)) + tailSlack.value })
const top = () => props.host && root.value
  ? Math.max(0, props.host.getBoundingClientRect().top - root.value.getBoundingClientRect().top) : 0
function rememberAnchor(force = false) {
  const host = props.host
  if (!host || (props.following && !force)) { anchor = undefined; return }
  const viewport = host.getBoundingClientRect()
  const node = [...(root.value?.querySelectorAll('.markdown-body p, .markdown-body li, .user-text, .spine-head') ?? [])]
    .find(node => { const rect = node.getBoundingClientRect(); return rect.bottom > viewport.top && rect.top < viewport.bottom })
  anchor = node ? { node, top: node.getBoundingClientRect().top - viewport.top, scrollTop: host.scrollTop } : undefined
}
function range() {
  if (frozen()) return
  const next = heights.window(top(), props.host?.clientHeight ?? 800)
  start.value = next.start
  end.value = next.end
  emit('range', heights.ids.slice(next.start, next.end))
}
function frozen() {
  const modal = [...document.querySelectorAll('.el-dialog')].some(node => node.getBoundingClientRect().width > 0)
  if (modal && !modalObserver) {
    modalObserver = new MutationObserver(() => {
      if (frozen()) return
      if (props.following) void bottom()
      else schedule()
    })
    modalObserver.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['style', 'class'] })
  } else if (!modal && modalObserver) { modalObserver.disconnect(); modalObserver = undefined }
  return selectionFrozen || modal
}
function schedule() {
  if (frame) return
  frame = requestAnimationFrame(async () => {
    frame = 0
    const remembered = anchor
    range()
    await nextTick()
    if (anchor === remembered) { restoreAnchor(remembered); rememberAnchor() }
  })
}
function restoreAnchor(remembered = anchor) {
  const host = props.host
  if (host && !props.following && remembered?.node.isConnected)
    host.scrollTop += remembered.node.getBoundingClientRect().top - host.getBoundingClientRect().top - remembered.top
}
function onScroll() {
  const host = props.host
  if (host && anchor?.node.isConnected) {
    const expected = anchor.top - (host.scrollTop - anchor.scrollTop)
    const actual = anchor.node.getBoundingClientRect().top - host.getBoundingClientRect().top
    // A content resize can also dispatch scroll. Keep the pre-layout anchor until measured().
    if (Math.abs(actual - expected) > 1) return
    if (Math.abs(host.scrollTop - anchor.scrollTop) > 0.5) positioning++
  }
  rememberAnchor()
  schedule()
}
function selectionChanged() {
  const selection = window.getSelection()
  const frozen = !!selection && !selection.isCollapsed && !!selection.anchorNode &&
    !!root.value?.contains(selection.anchorNode)
  if (selectionFrozen === frozen) return
  selectionFrozen = frozen
  if (!frozen) schedule()
}
function row(node: Element | ComponentPublicInstance | null, id: string) {
  const old = rows.get(id)
  if (old && old !== node) { observer?.unobserve(old); rows.delete(id) }
  if (node instanceof HTMLElement) { rows.set(id, node); observer?.observe(node) }
}
async function measured(nodes: HTMLElement[]) {
  const position = positioning
  const remembered = anchor
  const first = heights.at(top())
  const firstId = heights.ids[first]
  const priorOffset = heights.offset(first)
  let changed = false
  for (const node of nodes) {
    changed = heights.measure(node.dataset.virtualRun!, node.getBoundingClientRect().height) || changed
  }
  if (!changed) return
  revision.value++
  await nextTick()
  const host = props.host
  if (!host || disposed || position !== positioning) return
  if (props.following) await bottom()
  else if (remembered?.node.isConnected) {
    host.scrollTop += remembered.node.getBoundingClientRect().top - host.getBoundingClientRect().top - remembered.top
  } else if (firstId && heights.index(firstId) >= 0) {
    host.scrollTop += heights.offset(heights.index(firstId)) - priorOffset
  }
  range()
  await nextTick()
  if (disposed || (!props.following && position !== positioning)) return
  restoreAnchor(remembered)
  rememberAnchor()
}
async function bottom() {
  if (frozen()) return
  const position = ++positioning
  tailSlack.value = 0
  start.value = Math.max(0, props.runs.length - 3)
  end.value = props.runs.length
  await nextTick()
  if (disposed || position !== positioning) return
  const host = props.host
  if (host) host.scrollTop = host.scrollHeight
  range()
}
async function locate(id: string) {
  const index = heights.index(id)
  if (index < 0) return false
  const position = ++positioning
  window.getSelection()?.removeAllRanges()
  selectionFrozen = false
  start.value = Math.max(0, index - 1)
  end.value = Math.min(props.runs.length, index + 3)
  await nextTick()
  if (disposed || position !== positioning) return false
  const node = rows.get(id), host = props.host
  if (node && host) host.scrollTop += node.getBoundingClientRect().top - host.getBoundingClientRect().top
  rememberAnchor()
  return true
}
function align(node: Element, inset = 0) {
  const host = props.host
  if (!host) return
  positioning++
  host.scrollTop += node.getBoundingClientRect().top - host.getBoundingClientRect().top - inset
  anchor = { node, top: node.getBoundingClientRect().top - host.getBoundingClientRect().top, scrollTop: host.scrollTop }
  schedule()
}
function hold() {
  positioning++
  rememberAnchor(true)
  const host = props.host, content = host?.firstElementChild
  if (host && content) {
    const style = getComputedStyle(host)
    const used = content.getBoundingClientRect().height + parseFloat(style.paddingTop) + parseFloat(style.paddingBottom)
    // Preserve the blank bottom of a short page while older rows are prepended.
    tailSlack.value += Math.max(0, host.clientHeight - used)
  }
}
watch(() => props.runs.map(run => run.id), async ids => {
  if (!anchor?.node.isConnected) rememberAnchor()
  const previous = anchor
  const oldTop = top()
  const first = heights.ids[heights.at(oldTop)]
  const prior = first ? heights.offset(heights.index(first)) : 0
  const frozenIds = heights.ids.slice(start.value, end.value)
  heights.reset(ids)
  revision.value++
  if (frozen()) {
    const indices = frozenIds.map(id => heights.index(id)).filter(index => index >= 0)
    if (indices.length) { start.value = Math.min(...indices); end.value = Math.max(...indices) + 1 }
    return
  }
  if (props.following) { await bottom(); return }
  const delta = first && heights.index(first) >= 0 ? heights.offset(heights.index(first)) - prior : 0
  const window = heights.window(oldTop + delta, props.host?.clientHeight ?? 800)
  if (!selectionFrozen) { start.value = window.start; end.value = window.end }
  await nextTick()
  const host = props.host
  if (previous?.node.isConnected && host)
    host.scrollTop += previous.node.getBoundingClientRect().top - host.getBoundingClientRect().top - previous.top
  else if (host) host.scrollTop += delta
  range()
  await nextTick()
  restoreAnchor(previous)
  rememberAnchor()
}, { immediate: true })
watch(() => props.scopeKey, () => { anchor = undefined; selectionFrozen = false; void bottom() })
watch(() => props.host, (host, old) => {
  old?.removeEventListener('scroll', onScroll)
  host?.addEventListener('scroll', onScroll, { passive: true })
}, { immediate: true })
onMounted(() => {
  observer = new ResizeObserver(entries => {
    for (const entry of entries) pendingMeasurements.add(entry.target as HTMLElement)
    if (!measureFrame) measureFrame = requestAnimationFrame(() => {
      measureFrame = 0
      const nodes = [...pendingMeasurements].filter(node => node.isConnected)
      pendingMeasurements.clear()
      void measured(nodes)
    })
  })
  for (const node of rows.values()) observer.observe(node)
  document.addEventListener('selectionchange', selectionChanged)
  void bottom()
})
onBeforeUnmount(() => {
  disposed = true
  observer?.disconnect()
  modalObserver?.disconnect()
  props.host?.removeEventListener('scroll', onScroll)
  document.removeEventListener('selectionchange', selectionChanged)
  cancelAnimationFrame(frame)
  cancelAnimationFrame(measureFrame)
})
defineExpose({ bottom, locate, align, hold })
</script>
<template>
  <div ref="root" class="virtual-history">
    <div class="history-spacer" :style="{ height: `${before}px` }" aria-hidden="true" />
    <div v-for="run in visible" :key="run.id" :ref="node => row(node, run.id)" :data-virtual-run="run.id" class="virtual-history-row">
      <slot :run="run" />
    </div>
    <div class="history-spacer" :style="{ height: `${after}px` }" aria-hidden="true" />
  </div>
</template>
<style scoped>
.virtual-history, .virtual-history-row { display: flow-root; overflow-anchor: none; }
.history-spacer { pointer-events: none; }
</style>
