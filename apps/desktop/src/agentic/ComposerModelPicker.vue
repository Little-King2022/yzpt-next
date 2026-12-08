<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import {
  ListboxContent,
  ListboxGroup,
  ListboxGroupLabel,
  ListboxItem,
  ListboxItemIndicator,
  ListboxRoot,
  PopoverContent,
  PopoverPortal,
  PopoverRoot,
  PopoverTrigger,
} from 'reka-ui'
import Icon from '../app/Icon.vue'
import { t } from '../app/i18n'
import type { ReasoningEffort } from '../stores/agent'
import { popoverHost } from '../ui/layers'
import ComposerEffortSlider from './ComposerEffortSlider.vue'

interface ModelOption {
  value: string
  label: string
  group: { key: string; label: string }
  effortSupported: boolean
}

const props = defineProps<{
  modelId: string
  modelLabel: string
  options: ModelOption[]
  effort: ReasoningEffort
  effortOptions: { value: ReasoningEffort; label: string }[]
  effortSupported: boolean
  switching: boolean
  configured: boolean
}>()
const emit = defineEmits<{
  select: [value: string]
  effort: [value: ReasoningEffort]
  settings: []
}>()

const anchor = ref<HTMLElement>(),
  modelRow = ref<HTMLElement>(),
  optionsPanel = ref<HTMLElement>(),
  modelList = ref<HTMLElement>(),
  host = ref<HTMLElement | string>('body'),
  open = ref(false),
  choosingModel = ref(false),
  panelHeight = ref<number>()
const chipUnavailable = computed(() => props.switching && !props.effortSupported)
const showModelList = computed(() => choosingModel.value || !props.effortSupported)
const activeView = computed(() => showModelList.value ? modelList.value : optionsPanel.value)
const effortLabel = computed(() => props.effortOptions.find(({ value }) => value === props.effort)?.label)
const chipLabel = computed(() => [
  `${t('settingsModel')} ${props.modelLabel}`,
  props.effortSupported && `${t('reasoningEffort')} ${effortLabel.value}`,
].filter(Boolean).join('，'))
const groupedModels = computed(() => {
  const groups = new Map<string, { label: string; items: ModelOption[] }>()
  for (const model of props.options) {
    const group = groups.get(model.group.key)
    if (group) group.items.push(model)
    else groups.set(model.group.key, { label: model.group.label, items: [model] })
  }
  return groups
})

onMounted(() => (host.value = popoverHost(anchor.value)))

watch(activeView, (view, _, onCleanup) => {
  if (!view) {
    panelHeight.value = undefined
    return
  }
  const measure = () => { panelHeight.value = view.offsetHeight }
  measure()
  const observer = new ResizeObserver(measure)
  observer.observe(view)
  onCleanup(() => observer.disconnect())
}, { flush: 'post' })

watch(showModelList, async (showList) => {
  if (!open.value) return
  await nextTick()
  if (showList) focusModel()
  else if (props.switching) optionsPanel.value?.querySelector('input')?.focus()
  else modelRow.value?.focus()
})
watch(() => props.configured, configured => {
  if (!configured) open.value = false
})

function setOpen(value: boolean) {
  if (value && chipUnavailable.value) return
  if (value) choosingModel.value = false
  open.value = value
}

function focusModel() {
  const list = modelList.value
  const target = list?.querySelector<HTMLElement>('[aria-selected="true"]')
    ?? list?.querySelector<HTMLElement>('[role="option"]')
  target?.focus()
}

function onOpenAutoFocus(event: Event) {
  if (!showModelList.value) return
  event.preventDefault()
  focusModel()
}

function chooseModel(option: ModelOption) {
  if (props.switching) return
  if (option.effortSupported) choosingModel.value = false
  else open.value = false
  if (option.value !== props.modelId) emit('select', option.value)
}
</script>

<template>
  <span ref="anchor" class="model-picker-anchor">
    <PopoverRoot v-if="configured" :open="open" @update:open="setOpen">
      <PopoverTrigger type="button" class="model-picker-chip" :aria-label="chipLabel" :aria-disabled="chipUnavailable">
        <Icon name="flash" :size="15" class="model-picker-mark" />
        <span class="model-picker-name">{{ modelLabel }}</span>
        <span v-if="effortSupported" class="model-picker-level">
          <Transition name="effort-readout"><span :key="effort">{{ effortLabel }}</span></Transition>
        </span>
      </PopoverTrigger>
      <PopoverPortal :to="host">
        <PopoverContent
          class="y-popover model-picker-panel"
          side="top"
          align="end"
          :side-offset="9"
          :collision-padding="12"
          data-own-keys
          :aria-label="t(showModelList ? 'modelPicker' : 'reasoningEffort')"
          :aria-labelledby="undefined"
          @open-auto-focus="onOpenAutoFocus"
        >
          <div class="model-picker-views" :style="{ height: panelHeight === undefined ? undefined : `${panelHeight}px` }">
            <div v-if="effortSupported" ref="optionsPanel" class="model-picker-view model-picker-options" :inert="showModelList" :aria-hidden="showModelList">
              <div class="model-picker-effort-card">
                <div class="model-picker-card-header">
                  <Icon name="flash" :size="17" class="model-picker-emblem" />
                  <div class="model-picker-strength-value" aria-hidden="true">
                    <Transition name="effort-readout"><strong :key="effort">{{ effortLabel }}</strong></Transition>
                  </div>
                  <button ref="modelRow" type="button" class="model-picker-current" :aria-label="t('modelPicker')" :disabled="switching" @click="choosingModel = true">
                    <span class="model-picker-name">{{ modelLabel }}</span>
                    <Icon name="chevron_right" :size="12" />
                  </button>
                </div>
                <ComposerEffortSlider :model-value="effort" :options="effortOptions" @update:model-value="emit('effort', $event)" />
              </div>
            </div>
            <div ref="modelList" class="model-picker-view model-picker-list-view" :inert="!showModelList" :aria-hidden="!showModelList">
              <div class="model-picker-list-header">
                <button v-if="effortSupported" type="button" class="model-picker-panel-icon" :aria-label="t('composerModelBack')" :title="t('composerModelBack')" @click="choosingModel = false">
                  <Icon name="arrow_left" :size="15" />
                </button>
                <span class="model-picker-heading">{{ t('modelPicker') }}</span>
              </div>
              <ListboxRoot :model-value="modelId" selection-behavior="replace" class="model-picker-list-root" loop>
                <ListboxContent class="model-picker-list" :aria-label="t('modelPicker')">
                  <ListboxGroup v-for="[key, group] in groupedModels" :key="key" class="model-picker-group">
                    <ListboxGroupLabel class="model-picker-provider">{{ group.label }}</ListboxGroupLabel>
                    <ListboxItem
                      v-for="option in group.items"
                      :key="option.value"
                      :value="option.value"
                      class="model-picker-item"
                      :disabled="switching"
                      @select="chooseModel(option)"
                    >
                      <span class="model-picker-name">{{ option.label }}</span>
                      <ListboxItemIndicator class="model-picker-check">
                        <Icon name="checkmark" :size="15" />
                      </ListboxItemIndicator>
                    </ListboxItem>
                  </ListboxGroup>
                </ListboxContent>
              </ListboxRoot>
            </div>
          </div>
        </PopoverContent>
      </PopoverPortal>
    </PopoverRoot>
    <button v-else type="button" class="model-picker-chip" :aria-label="t('modelConfiguration')" @click="emit('settings')">
      <Icon name="settings" :size="15" class="model-picker-mark" />
      <span class="model-picker-name">{{ t('modelNotConfigured') }}</span>
    </button>
  </span>
</template>

<style scoped>
.model-picker-anchor,
:global(.y-popover.model-picker-panel) {
  --picker-surface: light-dark(#fff, #252730);
  --picker-ink: light-dark(#252836, #f0f1fa);
  --picker-muted: light-dark(#646775, #bfc1d0);
  --picker-line: light-dark(#dedfe6, #424551);
  --picker-wash: light-dark(#f1f2f6, #343640);
  --picker-hover: light-dark(#f7f7fa, #2e303a);
  --picker-accent: light-dark(#405fc9, #a6b7ff);
}
.model-picker-anchor {
  display: inline-flex;
  min-width: 0;
  max-width: min(100%, 240px);
}
.model-picker-chip {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  max-width: 100%;
  height: 30px;
  gap: 6px;
  padding: 0 11px;
  border: 0;
  border-radius: 999px;
  background: var(--picker-wash);
  color: var(--picker-ink);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
  transition: background 150ms ease, transform 150ms ease;
}
.model-picker-chip[aria-disabled='true'] { opacity: 0.64; cursor: default; }
.model-picker-chip:not([aria-disabled='true']):is(:hover, [data-state='open']) {
  background: color-mix(in srgb, var(--picker-ink) 5%, var(--picker-wash));
}
.model-picker-chip:not([aria-disabled='true']):active { transform: scale(0.975); }
.model-picker-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-picker-mark { flex: none; }
.model-picker-level {
  display: grid;
  flex: none;
  color: var(--picker-muted);
  font-weight: 450;
  text-align: center;
}
@container composer (max-width: 280px) {
  .model-picker-chip { gap: 4px; padding-inline: 7px; }
  .model-picker-chip .model-picker-name { display: none; }
}

:global(.y-popover.model-picker-panel) {
  width: 292px;
  min-width: 0;
  max-width: calc(100vw - 24px);
  max-height: min(348px, var(--reka-popover-content-available-height, 348px));
  display: flex;
  flex-direction: column;
  padding: 6px;
  overflow: hidden;
  border: 1px solid var(--picker-line);
  border-radius: 19px;
  background: var(--picker-surface);
  color: var(--picker-ink);
  box-shadow: 0 12px 32px -10px #151a362e, 0 2px 6px -3px #151a361c;
  transform-origin: var(--reka-popover-content-transform-origin, bottom right);
}
:global(.y-popover.model-picker-panel[data-state='open']) { animation: model-panel-in 180ms cubic-bezier(.2,.8,.2,1) both; }
:global(.y-popover.model-picker-panel[data-state='closed']) { animation: model-panel-out 115ms ease-in both; pointer-events: none; }
@keyframes model-panel-in {
  from { opacity: 0; transform: translateY(5px) scale(.97); }
}
@keyframes model-panel-out {
  to { opacity: 0; transform: translateY(3px) scale(.985); }
}

.model-picker-views {
  position: relative;
  min-height: 0;
  transition: height 200ms var(--yz-ease);
}
.model-picker-view {
  max-height: min(332px, calc(var(--reka-popover-content-available-height, 348px) - 16px));
  opacity: 1;
  transition: opacity 150ms ease;
}
.model-picker-view[inert] {
  position: absolute;
  inset: 0 0 auto;
  opacity: 0;
  pointer-events: none;
}
.model-picker-options { overflow: auto; }
.model-picker-effort-card { padding: 7px 8px 6px; }
.model-picker-card-header {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
  margin-bottom: 12px;
}
.model-picker-emblem {
  position: absolute;
  inset: 3px auto auto 1px;
  color: var(--picker-accent);
}
.model-picker-strength-value {
  display: grid;
  color: var(--picker-accent);
  font-size: 17px;
  line-height: 23px;
  text-align: center;
}
.model-picker-strength-value strong { font-weight: 650; }
.model-picker-strength-value > *,
.model-picker-level > * { grid-area: 1 / 1; }
.effort-readout-enter-active,
.effort-readout-leave-active {
  transition: opacity 110ms ease, filter 120ms ease, transform 120ms ease;
}
.effort-readout-enter-from { opacity: 0; filter: blur(2px); transform: translateY(3px); }
.effort-readout-leave-to { opacity: 0; filter: blur(2px); transform: translateY(-3px); }
.model-picker-current {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 100%;
  min-height: 24px;
  padding: 2px 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--picker-muted);
  font: inherit;
  font-size: 14px;
  cursor: pointer;
  transition: color 150ms ease, background 150ms ease;
}
.model-picker-current:not(:disabled):hover { color: var(--picker-ink); background: var(--picker-wash); }
.model-picker-current:disabled { cursor: default; }
.model-picker-current > .icon { opacity: .7; flex: none; }

.model-picker-list-view { display: flex; flex-direction: column; min-height: 0; }
.model-picker-list-header { display: flex; align-items: center; gap: 6px; padding: 3px 7px 5px; min-height: 32px; }
.model-picker-heading { color: var(--picker-ink); font-size: 13px; font-weight: 600; }
.model-picker-panel-icon {
  display: grid;
  place-items: center;
  width: 25px;
  height: 25px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: var(--picker-hover);
  color: var(--picker-muted);
  cursor: pointer;
}
.model-picker-panel-icon:hover { background: var(--picker-wash); }
.model-picker-list-root { overflow: hidden auto; min-height: 0; scrollbar-width: thin; }
.model-picker-list { padding: 0 1px 1px; outline: none; }
.model-picker-group + .model-picker-group { margin-top: 5px; border-top: 1px solid var(--picker-line); padding-top: 5px; }
.model-picker-provider { padding: 4px 10px; font-size: 11px; color: var(--picker-muted); overflow-wrap: anywhere; }
.model-picker-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 35px;
  padding: 3px 10px;
  border-radius: 11px;
  color: var(--picker-ink);
  font-size: 14px;
  cursor: pointer;
  transition: background 130ms ease;
}
.model-picker-item[data-state='checked'] { background: var(--picker-wash); font-weight: 550; }
.model-picker-item:hover:not([data-state='checked']) { background: var(--picker-hover); }
.model-picker-check { display: inline-flex; flex: none; color: var(--picker-accent); }
.model-picker-anchor .model-picker-chip:focus-visible,
.model-picker-current:focus-visible,
.model-picker-panel-icon:focus-visible,
.model-picker-item:focus-visible { outline: 2px solid var(--picker-accent); outline-offset: -2px; }
:root[data-motion='reduced'] .model-picker-chip,
:global(:root[data-motion='reduced'] .y-popover.model-picker-panel[data-state]),
:root[data-motion='reduced'] .model-picker-current,
:root[data-motion='reduced'] .model-picker-views,
:root[data-motion='reduced'] .model-picker-view,
:root[data-motion='reduced'] .model-picker-item,
:root[data-motion='reduced'] .effort-readout-enter-active,
:root[data-motion='reduced'] .effort-readout-leave-active {
  animation: none;
  transition: none;
}
@media (prefers-reduced-motion: reduce) {
  .model-picker-chip,
  :global(.y-popover.model-picker-panel[data-state]),
  .model-picker-current,
  .model-picker-views,
  .model-picker-view,
  .model-picker-item,
  .effort-readout-enter-active,
  .effort-readout-leave-active {
    animation: none;
    transition: none;
  }
}
</style>
