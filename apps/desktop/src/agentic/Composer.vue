<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuItemIndicator,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuTrigger,
} from 'reka-ui'
import { useDictation } from './useDictation'
import { modelKey, useAgent, type Reference } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import { useWorkbenchMode } from '../stores/mode'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { submitsPrompt } from '../workbench/mode'
import { useAgentic } from './workspace'
import AttachmentChip from './AttachmentChip.vue'
import ComposerContextMeter from './ComposerContextMeter.vue'
import ComposerModelPicker from './ComposerModelPicker.vue'
import VoiceScope from './VoiceScope.vue'
import { mt } from '../modelops/zh-CN'

const agent = useAgent(),
  workbench = useWorkbench(),
  panel = useAgentic()
const draftKey = computed(() => JSON.stringify([agent.historyScopeKey,
  agent.conversationId ? '' : agent.workshopTaskId]))
const prompt = computed({
  get: () => panel.composerDrafts.get(draftKey.value) || '',
  set: (value: string) => {
    if (value) panel.composerDrafts.set(draftKey.value, value)
    else panel.composerDrafts.delete(draftKey.value)
  },
})
const form = ref<HTMLFormElement>(),
  input = ref<HTMLTextAreaElement>(),
  pointerLight = ref({ x: 50, y: 0, active: false }),
  composing = ref(false),
  dragDepth = ref(0),
  /** Files still uploading, shown as placeholder cards until their attachment arrives. */
  pending = ref<{ key: string; name: string }[]>([])
const dragging = computed(() => dragDepth.value > 0)
const uploading = computed(() => pending.value.length)
const mention = ref<{ start: number; query: string } | null>(null),
  results = ref<Reference[]>([]),
  highlight = ref(0)
let searchTimer: ReturnType<typeof setTimeout> | undefined

const configured = computed(() => !!agent.composerModel)
const model = computed(() => agent.composerModel?.model)
const deepSearchActive = computed(() => configured.value && agent.webSearchEnabled && agent.deepSearch)
const modelOptions = computed(() => agent.modelChoices.map((item) => ({
  value: modelKey(item),
  label: item.model_id,
  group: { key: item.profile_id, label: item.profile_name },
  effortSupported: item.model.reasoning_effort_supported,
})))
const workshop = computed(() => agent.conversationScope === 'modelops')
const selection = computed(() => workshop.value || agent.globalConversation ? undefined : workbench.activeObservation)
const editingRecommendation = ref(false)
const recommendationReady = computed(() => configured.value && !agent.submitting && !agent.savingModel &&
  uploading.value === 0 && !dictation.value && !finishing.value && !composing.value)
const canSend = computed(
  () => recommendationReady.value && !!prompt.value.trim(),
)
const contextUsage = computed(() => {
  const usage = agent.selected?.context_usage
  const used = Number(usage?.used_tokens_estimate)
  const capacity = Number(usage?.window_tokens)
  if (!Number.isFinite(used) || used < 0 || !Number.isFinite(capacity) || capacity <= 0) return null
  return { used, capacity }
})
const refLabels: Record<string, TextKey> = {
  experiment: 'refExperiment',
  observation: 'refObservation',
  dataset: 'refDataset',
  field: 'refField',
  plot: 'refPlot',
  sensor: 'refSensor',
  attachment: 'refAttachment',
  artifact: 'refArtifact',
  analysis: 'phenotyping',
  report: 'refReport',
  recipe: 'refRecipe',
  selection_set: 'refSelectionSet',
  plot_comparison: 'refPlotComparison',
  measurement_batch: 'refMeasurementBatch',
  material: 'refMaterial',
  trial_plot: 'refTrialPlot',
  job: 'navJobs',
  measurement: 'refMeasurement',
  pointcloud_result: 'refPointcloudResult',
  raster_regression: 'refRasterRegression',
}
const efforts = ['default', 'off', 'low', 'medium', 'high'] as const
const effortOptions = computed(() => efforts.map((value) => ({ value, label: t(effortLabels[value]) })))
const effortLabels: Record<(typeof efforts)[number], TextKey> = {
  default: 'effortDefault',
  off: 'effortOff',
  low: 'effortLow',
  medium: 'effortMedium',
  high: 'effortHigh',
}
let mentionAfterMenu = false
let folderAfterMenu = false
function closeToolsMenu(event: Event) {
  if (folderAfterMenu) {
    event.preventDefault()
    folderAfterMenu = false
    return
  }
  if (!mentionAfterMenu) return
  event.preventDefault()
  mentionAfterMenu = false
  openMention()
}
async function pickFolderFromMenu() {
  const focus = agent.composerFocus
  folderAfterMenu = true
  try {
    await pickDataFolder()
  } finally {
    if (focus === agent.composerFocus) focusInput()
  }
}
async function send() {
  if (!canSend.value) return
  const value = prompt.value
  const focus = agent.composerFocus
  prompt.value = ''
  const intent = editingRecommendation.value ? 'editedRecommendation' : 'message'
  const accepted = await workbench.perform(() => agent.submit(value, undefined, intent))
  if (accepted && focus === agent.composerFocus) editingRecommendation.value = false
  if (!accepted && focus === agent.composerFocus && !prompt.value) prompt.value = value
}
function keydown(event: KeyboardEvent) {
  if (mention.value && results.value.length) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      highlight.value = (highlight.value + step + results.value.length) % results.value.length
      return
    }
    if ((event.key === 'Enter' || event.key === 'Tab') && !composing.value) {
      event.preventDefault()
      choose(results.value[highlight.value])
      return
    }
  }
  if (event.key === 'Escape' && mention.value) {
    mention.value = null
    return
  }
  if (!composing.value && submitsPrompt(event)) {
    event.preventDefault()
    void send()
  }
}
/** `@` at a word boundary opens the entity picker; the query runs to the caret. */
function detectMention() {
  const element = input.value
  if (!element) return
  if (!element.value.trim()) editingRecommendation.value = false
  if (workshop.value) return
  const before = prompt.value.slice(0, element.selectionStart)
  const match = /(^|\s)@([^\s@]{0,40})$/.exec(before)
  mention.value = match ? { start: before.length - match[2].length - 1, query: match[2] } : null
}
watch(
  () => mention.value?.query,
  (query) => {
    clearTimeout(searchTimer)
    if (query == null) return (results.value = [])
    searchTimer = setTimeout(async () => {
      try {
        results.value = await agent.searchReferences(query)
        highlight.value = 0
      } catch {
        results.value = []
      }
    }, 120)
  },
)
function choose(item: Reference | undefined) {
  if (!item || !mention.value) return
  const end = mention.value.start + 1 + mention.value.query.length
  prompt.value = prompt.value.slice(0, mention.value.start) + prompt.value.slice(end)
  if (!agent.references.some((ref) => ref.type === item.type && ref.id === item.id))
    agent.references = [...agent.references, item]
  mention.value = null
  void nextTick(() => input.value?.focus())
}
function openMention() {
  const element = input.value
  if (!element) return
  const position = element.selectionStart ?? prompt.value.length
  const spacer = position > 0 && !/\s$/.test(prompt.value.slice(0, position)) ? ' ' : ''
  prompt.value = prompt.value.slice(0, position) + spacer + '@' + prompt.value.slice(position)
  void nextTick(() => {
    element.focus()
    element.selectionStart = element.selectionEnd = position + spacer.length + 1
    detectMention()
  })
}
const basename = (path: string) => path.split(/[\\/]/).pop() || path
async function track<T>(names: string[], work: () => Promise<T>) {
  const entries = names.map((name): { key: string; name: string } => ({ key: crypto.randomUUID(), name }))
  pending.value = [...pending.value, ...entries]
  try {
    return await workbench.perform(work)
  } finally {
    const done = new Set(entries.map((entry) => entry.key))
    pending.value = pending.value.filter((entry) => !done.has(entry.key))
  }
}
async function pickFiles() {
  const focus = agent.composerFocus
  const paths = await window.yzpt.dialogs.open('attachment', true)
  if (focus === agent.composerFocus && paths?.length) await track(paths.map(basename), () => agent.attachPaths(paths))
}
async function pickDataFolder() {
  const focus = agent.composerFocus
  const paths = await window.yzpt.dialogs.open('source-directory')
  if (focus !== agent.composerFocus || !paths[0]) return
  const separator = prompt.value && !prompt.value.endsWith('\n') ? '\n' : ''
  prompt.value += separator + paths[0]
  focusInput()
}
async function drop(event: DragEvent) {
  dragDepth.value = 0
  const focus = agent.composerFocus
  const files = [...(event.dataTransfer?.files || [])]
  if (!files.length) return
  await track(
    files.map((file) => file.name),
    async () => {
      const paths: string[] = []
      for (const file of files) {
        const path = await window.yzpt.dialogs.dropped(file)
        if (path) paths.push(path)
      }
      if (focus === agent.composerFocus && paths.length) await agent.attachPaths(paths)
    },
  )
}
async function paste(event: ClipboardEvent) {
  const images = [...(event.clipboardData?.files || [])].filter((file) => file.type.startsWith('image/'))
  if (!images.length) return
  event.preventDefault()
  const focus = agent.composerFocus
  for (const image of images) {
    if (focus !== agent.composerFocus) break
    const name = image.name || `粘贴图像.${image.type.split('/')[1] || 'png'}`
    await track([name], () => agent.attachBlob(name, image))
  }
}
function focusInput() {
  void nextTick(() => {
    const element = input.value
    if (!element || element.disabled) return
    element.focus({ preventScroll: true })
    element.selectionStart = element.selectionEnd = element.value.length
  })
}
onMounted(focusInput)
const { dictation, finishing, toggleVoice, cancel: cancelVoice } = useDictation(input, prompt)
const mode = useWorkbenchMode()
watch(() => mode.mode, cancelVoice)
watch(() => agent.composerFocus, () => {
  editingRecommendation.value = false
  cancelVoice()
  focusInput()
})
onBeforeUnmount(() => clearTimeout(searchTimer))
function sendRecommendation(text: string) {
  if (recommendationReady.value) void workbench.perform(() => agent.submit(text, undefined, 'recommendation'))
}
async function editRecommendation(text: string) {
  const element = input.value
  if (!element || !recommendationReady.value) return
  const start = element.selectionStart
  prompt.value = prompt.value.slice(0, start) + text + prompt.value.slice(element.selectionEnd)
  editingRecommendation.value = true
  mention.value = null
  await nextTick()
  element.focus({ preventScroll: true })
  element.setSelectionRange(start + text.length, start + text.length)
}
function updatePointerLight(event: PointerEvent) {
  const element = form.value
  if (!element) return
  const rect = element.getBoundingClientRect()
  if (!rect.width || !rect.height) return
  pointerLight.value = {
    x: Math.round(((event.clientX - rect.left) / rect.width) * 1000) / 10,
    y: Math.round(((event.clientY - rect.top) / rect.height) * 1000) / 10,
    active: true,
  }
}
function clearPointerLight() {
  if (pointerLight.value.active) pointerLight.value = { ...pointerLight.value, active: false }
}
defineExpose({ focus: () => input.value?.focus(), recommendationReady, sendRecommendation, editRecommendation })
</script>
<template>
  <form
    ref="form"
    class="composer"
    :class="{ dragging, thinking: agent.active, 'glass-lit': pointerLight.active }"
    :style="{ '--glass-x': `${pointerLight.x}%`, '--glass-y': `${pointerLight.y}%` }"
    @submit.prevent="send"
    @pointermove="updatePointerLight"
    @pointerleave="clearPointerLight"
    @dragenter.prevent="dragDepth++"
    @dragover.prevent
    @dragleave="dragDepth = Math.max(0, dragDepth - 1)"
    @drop.prevent="drop"
  >
    <Transition name="drop-hint">
      <div v-if="dragging" class="drop-hint" aria-hidden="true">
        <Icon name="attach" :size="18" /><span>{{ t('attachFiles') }}</span>
      </div>
    </Transition>
    <div v-if="mention" class="mention-picker" role="listbox" :aria-label="t('mentionEntity')">
      <button
        v-for="(item, index) in results"
        :key="item.type + item.id"
        type="button"
        role="option"
        :aria-selected="index === highlight"
        :class="{ active: index === highlight }"
        @mousedown.prevent="choose(item)"
        @mouseenter="highlight = index"
      >
        <span class="mention-type">{{ t(refLabels[item.type] || 'details') }}</span>
        <span class="mention-label">{{ item.label }}</span>
        <span class="mention-detail">{{ item.parent_label || item.detail }}</span>
      </button>
      <span v-if="!results.length" class="mention-empty">{{ t('noMatches') }}</span>
    </div>
    <TransitionGroup v-if="selection || agent.references.length || agent.attachments.length || pending.length" tag="ul" name="token" class="composer-tokens">
      <li v-if="selection && agent.useSelection" class="token selection">
        <Icon name="layer" :size="13" /><span>{{ selection.name }}</span>
        <button type="button" :aria-label="t('remove')" @click="agent.useSelection = false"><Icon name="dismiss" :size="12" /></button>
      </li>
      <li v-else-if="selection" class="token ghost">
        <button type="button" class="token-restore" @click="agent.useSelection = true">
          <Icon name="add" :size="12" />{{ t('currentSelection') }}
        </button>
      </li>
      <li v-for="item in agent.references" :key="item.type + item.id" class="token reference" :data-type="item.type">
        <span class="token-kind">{{ t(refLabels[item.type] || 'details') }}</span><span>{{ item.label }}</span>
        <button type="button" :aria-label="t('remove')" @click="agent.references = agent.references.filter((x) => x !== item)"><Icon name="dismiss" :size="12" /></button>
      </li>
      <AttachmentChip
        v-for="item in agent.attachments"
        :key="item.id"
        :item="item"
        :scope="agent.conversationScope || undefined"
        :name="item.name"
        @open="panel.openPreview({ kind: 'attachment', id: item.id, scope: agent.conversationScope || undefined })"
        @remove="agent.attachments = agent.attachments.filter((x) => x !== item)"
      />
      <AttachmentChip v-for="entry in pending" :key="entry.key" :name="entry.name" />
    </TransitionGroup>
    <textarea
      ref="input"
      v-model="prompt"
      rows="2"
      :aria-label="t('agentPrompt')"
      :placeholder="workshop ? mt('cvPromptExample') : agent.isBotConversation ? t('botPromptPlaceholder') : t(workbench.workspace.path ? 'agentPromptExample' : 'agentPromptHome')"
      :readonly="!!dictation || finishing"
      @keydown="keydown"
      @input="detectMention"
      @click="detectMention"
      @paste="paste"
      @compositionstart="composing = true"
      @compositionend="composing = false"
    />
    <Transition name="voice-scope">
      <div v-if="dictation" class="composer-voice"><VoiceScope :analyser="dictation.analyser" /></div>
    </Transition>
    <div class="composer-bar">
      <div class="composer-tools">
        <button type="button" class="agent-icon-button" :aria-label="t('attachFiles')" :title="t('attachFiles')" :disabled="!configured" @click="pickFiles"><Icon name="attach" :size="17" /></button>
        <button v-if="agent.workshopTaskId" type="button" class="agent-icon-button composer-secondary" :aria-label="t('addDataFolder')" :title="t('addDataFolder')" @click="pickDataFolder"><Icon name="folder_open" :size="17" /></button>
        <button v-if="!workshop" type="button" class="agent-icon-button at composer-secondary" :aria-label="t('mentionEntity')" :title="t('mentionEntity') + ' @'" :disabled="!configured || agent.globalConversation" @click="openMention">@</button>
        <button type="button" class="agent-icon-button" :class="{ recording: dictation, finishing }" :aria-pressed="!!dictation" :aria-label="t(dictation ? 'stopRecording' : 'voiceInput')" :title="t(dictation ? 'stopRecording' : 'voiceInput')" :disabled="finishing" @click="workbench.perform(toggleVoice)"><span v-if="finishing" class="spinner small" /><Icon v-else :name="dictation ? 'stop' : 'mic'" :size="16" /></button>
        <button v-if="configured && agent.webSearchEnabled" type="button" class="agent-icon-button deep-search composer-secondary"
          :aria-label="t('webDeepSearch')" :title="t('webDeepSearch')" :aria-pressed="agent.deepSearch"
          :disabled="agent.active || agent.submitting" @click="agent.deepSearch = !agent.deepSearch">
          <Icon name="brain_circuit" :size="17" />
        </button>
        <DropdownMenuRoot :modal="false">
          <DropdownMenuTrigger type="button" class="agent-icon-button composer-more" :class="{ 'search-active': deepSearchActive }"
            :aria-label="deepSearchActive ? `${t('more')} · ${t('webDeepSearch')}` : t('more')"
            :title="deepSearchActive ? `${t('more')} · ${t('webDeepSearch')}` : t('more')">
            <Icon name="more_horizontal" :size="17" />
          </DropdownMenuTrigger>
          <DropdownMenuPortal>
            <DropdownMenuContent class="y-popover composer-tools-menu" side="top" align="start" :side-offset="8"
              :collision-padding="12" data-own-keys :aria-label="t('more')" @close-auto-focus="closeToolsMenu">
              <DropdownMenuItem v-if="agent.workshopTaskId" class="y-menu-item" @select="workbench.perform(pickFolderFromMenu)">
                <Icon name="folder_open" :size="16" />{{ t('addDataFolder') }}
              </DropdownMenuItem>
              <DropdownMenuItem v-if="!workshop" class="y-menu-item" :disabled="!configured || agent.globalConversation"
                @select="mentionAfterMenu = true">
                <span class="composer-menu-at" aria-hidden="true">@</span>{{ t('mentionEntity') }}
              </DropdownMenuItem>
              <DropdownMenuCheckboxItem v-if="configured && agent.webSearchEnabled" v-model="agent.deepSearch"
                class="y-menu-item" :disabled="agent.active || agent.submitting">
                <Icon name="brain_circuit" :size="16" />{{ t('webDeepSearch') }}
                <DropdownMenuItemIndicator class="y-menu-check"><Icon name="checkmark" :size="14" /></DropdownMenuItemIndicator>
              </DropdownMenuCheckboxItem>
            </DropdownMenuContent>
          </DropdownMenuPortal>
        </DropdownMenuRoot>
      </div>
      <div class="composer-settings">
        <ComposerContextMeter v-if="contextUsage" v-bind="contextUsage" />
        <div class="composer-model">
          <ComposerModelPicker
            :model-id="modelKey(agent.composerModel)"
            :model-label="agent.composerModel?.model_id ?? t('modelNotConfigured')"
            :options="modelOptions"
            :effort="agent.reasoningEffort"
            :effort-options="effortOptions"
            :effort-supported="!!model?.reasoning_effort_supported"
            :switching="agent.active || agent.submitting || agent.savingModel"
            :configured="configured"
            @select="workbench.perform(() => agent.chooseModel($event))"
            @effort="agent.reasoningEffort = $event"
            @settings="panel.openSettings('model')"
          />
        </div>
      </div>
      <div class="composer-actions">
        <button v-if="agent.active" type="button" class="stop-button" :aria-label="t('cancelRun')" :title="t('cancelRun')" :disabled="agent.cancelling" @click="workbench.perform(agent.cancel)"><span /></button>
        <button class="send-button" type="submit" :aria-label="t(agent.active ? 'supplementalInput' : 'sendMessage')" :title="t(agent.active ? 'supplementalInput' : 'sendMessage')" :disabled="!canSend"><Icon name="arrow_upload" :size="17" /></button>
      </div>
    </div>
  </form>
</template>
