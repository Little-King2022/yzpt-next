<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { CodeView, parsePatchFiles, type CodeViewOptions } from '@pierre/diffs'
import Icon from '../app/Icon.vue'
import { t } from '../app/i18n'
import { useWorkbench } from '../stores/workbench'
import YSegmented from '../ui/YSegmented.vue'

const props = defineProps<{ patch: string; truncated: boolean }>()
const workbench = useWorkbench()
const host = ref<HTMLDivElement>()
const layout = ref('unified')
const selectedHunk = ref(0)
const renderFailed = ref(false)
const copied = ref(false)
let viewer: CodeView | undefined
let copyTimer: ReturnType<typeof setTimeout> | undefined
const layouts = [
  { value: 'unified', label: t('codeDiffUnified') },
  { value: 'split', label: t('codeDiffSplit') },
]

const items = computed(() => {
  try {
    return parsePatchFiles(props.patch, { throwOnError: true })
      .flatMap((patch) => patch.files)
      .filter((file) => file.hunks.length)
      .map((fileDiff, index) => ({ id: String(index), type: 'diff' as const, fileDiff }))
  } catch {
    // Old events may have cut the last hunk in the middle of a line.
    return []
  }
})
const hunks = computed(() =>
  items.value.flatMap(({ id, fileDiff }) => fileDiff.hunks.map((hunk) => ({
    id,
    side: hunk.additionCount ? 'additions' as const : 'deletions' as const,
    lineNumber: hunk.additionCount ? hunk.additionStart : hunk.deletionStart,
  }))),
)
const options = computed<CodeViewOptions<undefined, undefined>>(() => ({
  diffStyle: layout.value === 'split' ? 'split' : 'unified',
  diffIndicators: 'classic',
  lineDiffType: 'word',
  hunkSeparators: 'metadata',
  disableFileHeader: items.value.length === 1,
  preferredHighlighter: 'shiki-js',
  themeType: workbench.theme,
  overflow: 'scroll',
  itemMetrics: { lineHeight: 22 },
  layout: { paddingTop: 0, paddingBottom: 0, gap: 8 },
  disableErrorHandling: true,
}))

function cleanUp() {
  viewer?.cleanUp()
  viewer = undefined
}

watch([host, items], ([element, files]) => {
  cleanUp()
  selectedHunk.value = 0
  if (!element || files.length === 0) return
  try {
    viewer = new CodeView(options.value)
    viewer.setup(element)
    viewer.setItems(files)
  } catch {
    cleanUp()
    renderFailed.value = true
  }
}, { flush: 'post' })
watch(options, (next) => viewer?.setOptions(next))
watch(() => props.patch, () => {
  renderFailed.value = false
  copied.value = false
})
onBeforeUnmount(() => {
  cleanUp()
  clearTimeout(copyTimer)
})

function goToHunk(next: number) {
  const hunk = hunks.value[next]
  if (!hunk || !viewer) return
  selectedHunk.value = next
  viewer.scrollTo({ type: 'line', align: 'start', ...hunk })
}

async function copy() {
  await navigator.clipboard.writeText(props.patch)
  copied.value = true
  clearTimeout(copyTimer)
  copyTimer = setTimeout(() => { copied.value = false }, 1400)
}
</script>

<template>
  <div class="code-diff">
    <div class="diff-tools">
      <YSegmented v-if="items.length && !renderFailed" v-model="layout"
        :options="layouts" :aria-label="t('codeDiffLayout')" size="sm" />
      <span class="spacer" />
      <template v-if="hunks.length > 1 && !renderFailed">
        <button type="button" class="agent-icon-button small" :aria-label="t('codeDiffPreviousHunk')"
          :title="t('codeDiffPreviousHunk')" :disabled="selectedHunk === 0" @click="goToHunk(selectedHunk - 1)">
          <Icon name="chevron_up" :size="14" />
        </button>
        <button type="button" class="agent-icon-button small" :aria-label="t('codeDiffNextHunk')"
          :title="t('codeDiffNextHunk')" :disabled="selectedHunk >= hunks.length - 1" @click="goToHunk(selectedHunk + 1)">
          <Icon name="chevron_down" :size="14" />
        </button>
      </template>
      <button v-if="!truncated" type="button" class="agent-icon-button small"
        :aria-label="t(copied ? 'copied' : 'codeDiffCopy')" :title="t(copied ? 'copied' : 'codeDiffCopy')"
        @click="workbench.perform(copy)">
        <Icon :name="copied ? 'checkmark' : 'copy'" :size="14" />
      </button>
    </div>
    <div v-if="items.length && !renderFailed" ref="host" class="diff-scroll" tabindex="0"
      role="region" :aria-label="t('codeDiffContents')" />
    <template v-else>
      <p v-if="!truncated" class="diff-note">{{ t('codeDiffDisplayFailed') }}</p>
      <pre class="diff-scroll raw-patch" tabindex="0">{{ patch }}</pre>
    </template>
  </div>
</template>

<style scoped>
.code-diff {
  min-width: 0;
  border-top: 1px solid var(--yz-border);
}
.diff-tools {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border-bottom: 1px solid var(--yz-border);
  background: var(--yz-bg);
}
.diff-scroll {
  --diffs-font-family: Consolas, 'Cascadia Mono', monospace;
  --diffs-font-size: 12px;
  --diffs-line-height: 22px;
  --diffs-bg-context-override: var(--yz-panel);
  --diffs-fg-number-override: var(--yz-muted);
  --diffs-bg-context-gutter-override: var(--yz-bg);
  --diffs-bg-separator-override: var(--yz-bg);
  --diffs-addition-color-override: var(--yz-accent);
  --diffs-deletion-color-override: var(--yz-danger);
  min-width: 0;
  max-height: min(52vh, 450px);
  overflow: auto;
  overscroll-behavior: contain;
}
.raw-patch {
  margin: 0;
  padding: 8px 12px;
  font: 12px/1.65 var(--diffs-font-family);
}
.diff-note {
  margin: 0;
  padding: 6px 10px;
  color: var(--yz-muted);
  font-size: 12px;
}
</style>
