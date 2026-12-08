<script setup lang="ts">
import { computed, ref } from 'vue'
import { TooltipContent, TooltipPortal, TooltipProvider, TooltipRoot, TooltipTrigger } from 'reka-ui'
import { t } from '../app/i18n'

const props = defineProps<{ used: number; capacity: number }>()

const open = ref(false)
const tokenCount = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })
const percent = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 })
const used = computed(() => Number.isFinite(props.used) ? Math.max(0, props.used) : 0)
const ratio = computed(() => used.value / props.capacity)
const progress = computed(() => Math.min(100, ratio.value * 100))
const style = computed(() => ({ '--context-progress': progress.value }))
const usedPercent = computed(() => t('contextUsedPercent').replace('{percent}', percent.format(ratio.value * 100)))
const usedTokens = computed(() => t('contextUsedTokens')
  .replace('{used}', tokenCount.format(used.value))
  .replace('{capacity}', tokenCount.format(props.capacity)))
</script>

<template>
  <TooltipProvider :delay-duration="220">
    <TooltipRoot v-model:open="open" disable-closing-trigger>
      <TooltipTrigger
        type="button"
        class="composer-context-trigger"
        :class="{ 'at-capacity': ratio >= 1, 'is-empty': !used }"
        :style="style"
        :aria-label="t('contextWindow')"
        @click="open = true"
      >
        <svg viewBox="0 0 24 24" class="composer-context-ring" aria-hidden="true">
          <circle cx="12" cy="12" r="8" />
          <circle cx="12" cy="12" r="8" pathLength="100" class="composer-context-arc" />
        </svg>
      </TooltipTrigger>
      <TooltipPortal>
        <TooltipContent
          class="composer-context-tooltip"
          :class="{ 'at-capacity': ratio >= 1 }"
          :style="style"
          :aria-label="`${usedPercent}，${usedTokens}`"
          side="top"
          :side-offset="10"
          :collision-padding="10"
          hide-when-detached
        >
          <div aria-hidden="true">
            <div class="composer-context-heading">
              <span>{{ t('contextWindow') }}</span>
              <strong>{{ usedPercent }}</strong>
            </div>
            <div class="composer-context-track"><div class="composer-context-fill" /></div>
            <div class="composer-context-tokens">{{ usedTokens }}</div>
          </div>
        </TooltipContent>
      </TooltipPortal>
    </TooltipRoot>
  </TooltipProvider>
</template>

<style scoped>
.composer-context-trigger {
  display: grid;
  flex: none;
  place-items: center;
  width: 29px;
  height: 29px;
  padding: 0;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--yz-accent);
  cursor: pointer;
  transition: background 160ms var(--yz-ease), color 160ms var(--yz-ease), scale 160ms var(--yz-ease);
}

.composer-context-trigger:hover,
.composer-context-trigger:focus-visible,
.composer-context-trigger[data-state='instant-open'],
.composer-context-trigger[data-state='delayed-open'] {
  background: var(--yz-hover);
}

.composer-context-trigger:active { scale: 0.91; }
.composer-context-trigger.at-capacity { color: var(--yz-danger); }

.composer-context-ring {
  display: block;
  width: 22px;
  height: 22px;
  transform: rotate(-90deg);
  fill: none;
  stroke: color-mix(in srgb, var(--yz-muted) 43%, transparent);
  stroke-width: 2.6;
}

.composer-context-arc {
  stroke: currentColor;
  stroke-linecap: round;
  stroke-dasharray: 100;
  stroke-dashoffset: calc(100 - var(--context-progress));
  transition: stroke-dashoffset 430ms var(--yz-ease-spring), opacity 180ms var(--yz-ease);
}

.is-empty .composer-context-arc { opacity: 0; }

:global(.composer-context-tooltip) {
  --context-highlight: color-mix(in srgb, #9cebd8 82%, var(--yz-accent));
  box-sizing: border-box;
  width: max-content;
  min-width: min(202px, calc(100vw - 20px));
  max-width: calc(100vw - 20px);
  padding: 11px 13px 10px;
  border: 1px solid color-mix(in srgb, var(--context-highlight) 21%, transparent);
  border-radius: 13px;
  background: linear-gradient(155deg, color-mix(in srgb, var(--yz-accent) 28%, #15201f), #172125 85%);
  color: #f3f9f7;
  box-shadow: 0 12px 27px #11251f36, 0 2px 6px #0b191c40;
  z-index: var(--yz-layer-workbench-popover);
  transform-origin: var(--reka-tooltip-content-transform-origin);
  animation: context-tooltip-in 180ms var(--yz-ease-spring);
  font-variant-numeric: tabular-nums;
}

:global(.composer-context-tooltip[data-state='closed']) { animation: context-tooltip-out 120ms var(--yz-ease); }
:global(.composer-context-tooltip.at-capacity) { --context-highlight: #ffb5a8; }

.composer-context-heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 3px 16px;
  font-size: 12px;
  font-weight: 600;
}

.composer-context-heading strong { color: var(--context-highlight); font-size: 13px; }

.composer-context-track {
  height: 3px;
  margin-top: 8px;
  overflow: hidden;
  border-radius: 2px;
  background: #d5efec25;
}

.composer-context-fill {
  width: calc(var(--context-progress) * 1%);
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, color-mix(in srgb, var(--context-highlight) 73%, var(--yz-accent)), var(--context-highlight));
  transition: width 430ms var(--yz-ease-spring);
}

.composer-context-tokens { margin-top: 7px; color: #d1dfdf; font-size: 11px; }

@keyframes context-tooltip-in {
  from { opacity: 0; transform: scale(0.96); }
}

@keyframes context-tooltip-out {
  to { opacity: 0; transform: scale(0.98); }
}

:root[data-motion='reduced'] .composer-context-trigger,
:root[data-motion='reduced'] .composer-context-arc,
:root[data-motion='reduced'] .composer-context-fill,
:global(:root[data-motion='reduced'] .composer-context-tooltip),
:global(:root[data-motion='reduced'] .composer-context-tooltip[data-state='closed']) {
  scale: none;
  transition: none;
  animation: none;
}

@media (prefers-reduced-motion: reduce) {
  .composer-context-trigger,
  .composer-context-trigger:active,
  .composer-context-arc,
  .composer-context-fill,
  :global(.composer-context-tooltip),
  :global(.composer-context-tooltip[data-state='closed']) {
    scale: none;
    transition: none;
    animation: none;
  }
}
</style>
