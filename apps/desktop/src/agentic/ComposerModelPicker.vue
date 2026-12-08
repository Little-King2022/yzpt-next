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
        <Icon name="sparkle" :size="16" class="model-picker-mark" />
        <span class="model-picker-name">{{ modelLabel }}</span>
        <span v-if="effortSupported" class="model-picker-level">
          <Transition name="effort-readout"><span :key="effort">{{ effortLabel }}</span></Transition>
        </span>
        <Icon name="chevron_up" :size="11" class="model-picker-chevron" />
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
                  <button ref="modelRow" type="button" class="model-picker-current" :aria-label="t('modelPicker')" :disabled="switching" @click="choosingModel = true">
                    <span class="model-picker-tile"><Icon name="sparkle" :size="17" /></span>
                    <span class="model-picker-name">{{ modelLabel }}</span>
                    <Icon name="chevron_right" :size="14" />
                  </button>
                  <div class="model-picker-strength" aria-hidden="true">
                    <span class="model-picker-heading">{{ t('reasoningEffort') }}</span>
                    <span class="model-picker-strength-value">
                      <Transition name="effort-readout"><strong :key="effort">{{ effortLabel }}</strong></Transition>
                    </span>
                  </div>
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
    <button v-else type="button" class="model-chip model-picker-chip" :aria-label="t('modelConfiguration')" @click="emit('settings')">
      <Icon name="settings" :size="15" class="model-picker-mark" />
      <span class="model-picker-name">{{ t('modelNotConfigured') }}</span>
    </button>
  </span>
</template>

<style scoped>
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
  padding: 0 7px;
  border: 1px solid color-mix(in srgb, var(--yz-accent) 13%, var(--yz-border));
  border-radius: 10px;
  background: color-mix(in srgb, var(--yz-accent-soft) 60%, var(--yz-panel));
  color: var(--yz-text);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
  transition: background 150ms var(--yz-ease), border-color 150ms var(--yz-ease), transform 150ms var(--yz-ease);
}
.model-picker-chip[aria-disabled='true'] { opacity: 0.64; cursor: default; }
.model-picker-chip:not([aria-disabled='true']):is(:hover, [data-state='open']) {
  border-color: color-mix(in srgb, var(--yz-accent) 36%, var(--yz-border));
  background: var(--yz-accent-soft);
}
.model-picker-chip:not([aria-disabled='true']):active { transform: scale(0.975); }
.model-picker-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-picker-mark { color: var(--yz-accent); flex: none; }
.model-picker-chevron { color: var(--yz-muted); flex: none; transition: transform 180ms var(--yz-ease); }
.model-picker-chip[data-state='open'] .model-picker-chevron { transform: rotate(180deg); }
.model-picker-level {
  display: grid;
  flex: none;
  min-width: 2em;
  padding: 1px 4px;
  border-radius: 4px;
  background: color-mix(in srgb, var(--yz-accent) 11%, transparent);
  color: var(--yz-accent);
  font-size: 10px;
  line-height: 1.35;
  text-align: center;
}
@container composer (max-width: 280px) {
  .model-picker-chip { gap: 4px; padding-inline: 5px; }
  .model-picker-chip .model-picker-name { display: none; }
}

:global(.y-popover.model-picker-panel) {
  width: 292px;
  min-width: 0;
  max-width: calc(100vw - 24px);
  max-height: min(348px, var(--reka-popover-content-available-height, 348px));
  display: flex;
  flex-direction: column;
  padding: 7px;
  overflow: hidden;
  border-radius: 15px;
  border-color: color-mix(in srgb, var(--yz-accent) 16%, var(--yz-border));
  background: linear-gradient(155deg, color-mix(in srgb, var(--yz-accent-soft) 38%, var(--yz-panel)), var(--yz-panel) 64%);
  transform-origin: var(--reka-popover-content-transform-origin, bottom right);
}
:global(.y-popover.model-picker-panel[data-state='open']) { animation: model-panel-in 165ms var(--yz-ease) both; }
:global(.y-popover.model-picker-panel[data-state='closed']) { animation: model-panel-out 130ms var(--yz-ease) both; pointer-events: none; }
@keyframes model-panel-in {
  from { opacity: 0; transform: translateY(3px); }
}
@keyframes model-panel-out {
  to { opacity: 0; transform: translateY(2px); }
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
.model-picker-effort-card { padding: 4px 5px 3px; }
.model-picker-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.model-picker-current {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  min-height: 36px;
  padding: 4px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  color: var(--yz-text);
  font: inherit;
  font-weight: 600;
  text-align: start;
  cursor: pointer;
  transition: background 150ms var(--yz-ease), border-color 150ms var(--yz-ease);
}
.model-picker-current:not(:disabled):hover { background: var(--yz-accent-soft); }
.model-picker-current:disabled { cursor: default; }
.model-picker-current:disabled > .icon { opacity: 0.4; }
.model-picker-current > .icon { margin-inline-start: auto; color: var(--yz-muted); flex: none; }
.model-picker-tile {
  display: grid;
  place-items: center;
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 7px;
  background: var(--yz-accent-soft);
  color: var(--yz-accent);
}
.model-picker-heading { color: var(--yz-muted); font-size: 11px; font-weight: 650; }
.model-picker-strength {
  display: grid;
  flex: none;
  justify-items: end;
  line-height: 1.2;
}
.model-picker-strength-value {
  display: grid;
  min-height: 21px;
  color: var(--yz-accent);
  font-size: 16px;
  font-weight: 650;
  line-height: 21px;
  text-align: end;
}
.model-picker-strength-value > *,
.model-picker-level > * { grid-area: 1 / 1; }
.effort-readout-enter-active,
.effort-readout-leave-active {
  transition: opacity 95ms ease, filter 110ms ease, transform 110ms ease;
}
.effort-readout-enter-from { opacity: 0; filter: blur(2px); transform: translateY(2px); }
.effort-readout-leave-to { opacity: 0; filter: blur(2px); transform: translateY(-2px); }

.model-picker-options { overflow: auto; }
.model-picker-list-view { display: flex; flex-direction: column; min-height: 0; }
.model-picker-list-header { display: flex; align-items: center; gap: 5px; padding: 1px 3px 6px; min-height: 29px; }
.model-picker-panel-icon {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--yz-icon);
  cursor: pointer;
}
.model-picker-panel-icon:hover { background: var(--yz-accent-soft); }
.model-picker-list-root { overflow: hidden auto; min-height: 0; scrollbar-width: thin; }
.model-picker-list { padding: 0 1px 1px; outline: none; }
.model-picker-group + .model-picker-group { border-top: 1px solid var(--yz-border); margin-top: 5px; padding-top: 5px; }
.model-picker-provider { padding: 3px 8px 4px; font-size: 11px; color: var(--yz-muted); overflow-wrap: anywhere; }
.model-picker-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-height: 34px;
  padding: 3px 8px;
  border: 1px solid transparent;
  border-radius: 8px;
  color: var(--yz-text);
  cursor: pointer;
  transition: background 130ms var(--yz-ease), border-color 130ms var(--yz-ease);
}
.model-picker-item[data-state='checked'] { background: var(--yz-accent-soft); font-weight: 600; }
.model-picker-item:hover:not([data-state='checked']) { background: var(--yz-hover); }
.model-picker-item:focus-visible { border-color: var(--yz-accent); outline: none; }
.model-picker-check { display: inline-flex; flex: none; color: var(--yz-accent); }
.model-picker-chip:focus-visible,
.model-picker-current:focus-visible,
.model-picker-panel-icon:focus-visible { outline: 2px solid var(--yz-accent); outline-offset: 1px; }

:root[data-motion='reduced'] .model-picker-chip,
:root[data-motion='reduced'] .model-picker-chevron,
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
  .model-picker-chevron,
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
