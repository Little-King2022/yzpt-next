<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSwitch from '../ui/YSwitch.vue'
import {
  applyComposerGlass,
  cachedAppearance,
  composerGlassRanges,
  composerGlassVars,
  defaultComposerGlass,
  normalizeAppearance,
  type ComposerGlass,
} from '../app/appearance'

const store = useWorkbench()
const saved = computed(
  () => normalizeAppearance(store.preferences.appearance ?? cachedAppearance()).composerGlass,
)
const draft = ref<ComposerGlass>({ ...saved.value })
watch(
  saved,
  (value) => {
    draft.value = { ...value }
  },
  { deep: true },
)

const isDefault = computed(
  () =>
    draft.value.enabled === defaultComposerGlass.enabled &&
    draft.value.transparency === defaultComposerGlass.transparency &&
    draft.value.blur === defaultComposerGlass.blur &&
    draft.value.lighting === defaultComposerGlass.lighting,
)
const previewVars = computed(() => composerGlassVars(draft.value))
const marks = {
  transparency: { [defaultComposerGlass.transparency]: '' },
  blur: { [defaultComposerGlass.blur]: '' },
  lighting: { [defaultComposerGlass.lighting]: '' },
}

function preview(patch: Partial<ComposerGlass>) {
  const next = { ...draft.value, ...patch }
  draft.value = next
  applyComposerGlass(next)
}
function commit(patch: Partial<ComposerGlass>) {
  const next = { ...draft.value, ...patch }
  draft.value = next
  applyComposerGlass(next)
  void store.perform(() => store.setAppearance({ composerGlass: next }))
}
function reset() {
  commit({ ...defaultComposerGlass })
}
</script>
<template>
  <div class="glass-card" data-testid="appearance-composer-glass">
    <div class="glass-preview" aria-hidden="true">
      <div class="gp-backdrop">
        <span class="gp-bubble"><i /><i class="short" /></span>
        <div class="gp-reply">
          <div class="gp-bars">
            <i class="b1" />
            <i class="b2" />
            <i class="b3" />
          </div>
          <span class="gp-lines">
            <i />
            <i class="mid" />
            <i class="accent" />
          </span>
        </div>
      </div>
      <div class="gp-composer" :class="{ active: draft.enabled }" :style="previewVars">
        <span class="gp-text" />
        <span class="gp-bar">
          <i class="gp-dot" />
          <i class="gp-dot" />
          <i class="gp-spacer" />
          <i class="gp-send" />
        </span>
      </div>
    </div>

    <div class="glass-head">
      <span class="glass-name">{{ t('composerGlass') }}</span>
      <button
        type="button"
        class="icon-button glass-reset"
        :class="{ hidden: isDefault }"
        :title="t('reset')"
        :aria-label="t('reset')"
        @click="reset"
      >
        <Icon name="arrow_reset" :size="15" />
      </button>
      <YSwitch
        :model-value="draft.enabled"
        :aria-label="t('composerGlass')"
        @change="(enabled) => commit({ enabled })"
      />
    </div>

    <div class="glass-sliders" :class="{ disabled: !draft.enabled }">
      <div class="glass-row">
        <span class="glass-label">{{ t('composerTransparency') }}</span>
        <el-slider
          :model-value="draft.transparency"
          :min="composerGlassRanges.transparency.min"
          :max="composerGlassRanges.transparency.max"
          :step="composerGlassRanges.transparency.step"
          :marks="marks.transparency"
          :disabled="!draft.enabled"
          :show-tooltip="false"
          :aria-label="t('composerTransparency')"
          @input="(value: number | number[]) => preview({ transparency: Number(value) })"
          @change="(value: number | number[]) => commit({ transparency: Number(value) })"
        />
        <span class="glass-value">{{ draft.transparency }}<small>%</small></span>
      </div>

      <div class="glass-row">
        <span class="glass-label">{{ t('composerBlur') }}</span>
        <el-slider
          :model-value="draft.blur"
          :min="composerGlassRanges.blur.min"
          :max="composerGlassRanges.blur.max"
          :step="composerGlassRanges.blur.step"
          :marks="marks.blur"
          :disabled="!draft.enabled"
          :show-tooltip="false"
          :aria-label="t('composerBlur')"
          @input="(value: number | number[]) => preview({ blur: Number(value) })"
          @change="(value: number | number[]) => commit({ blur: Number(value) })"
        />
        <span class="glass-value">{{ draft.blur }}<small>{{ t('unitPx') }}</small></span>
      </div>

      <div class="glass-row">
        <span class="glass-label">{{ t('composerLighting') }}</span>
        <el-slider
          :model-value="draft.lighting"
          :min="composerGlassRanges.lighting.min"
          :max="composerGlassRanges.lighting.max"
          :step="composerGlassRanges.lighting.step"
          :marks="marks.lighting"
          :disabled="!draft.enabled"
          :show-tooltip="false"
          :aria-label="t('composerLighting')"
          @input="(value: number | number[]) => preview({ lighting: Number(value) })"
          @change="(value: number | number[]) => commit({ lighting: Number(value) })"
        />
        <span class="glass-value">{{ draft.lighting }}<small>%</small></span>
      </div>
    </div>
  </div>
</template>
<style scoped>
.glass-card {
  display: flex;
  flex-direction: column;
  padding: 8px 8px 12px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  transition: border-color 0.12s;
}
.glass-card:hover,
.glass-card:focus-within {
  border-color: var(--yz-border-strong);
}

/* Miniature conversation with scrolling-like colourful elements behind the floating composer. */
.glass-preview {
  position: relative;
  height: 118px;
  border-radius: var(--yz-radius);
  border: 1px solid var(--yz-border);
  background:
    radial-gradient(
      circle at 18% 72%,
      color-mix(in srgb, var(--yz-accent) 18%, transparent),
      transparent 52%
    ),
    radial-gradient(
      circle at 82% 28%,
      color-mix(in srgb, var(--yz-warning) 16%, transparent),
      transparent 48%
    ),
    color-mix(in srgb, var(--yz-panel) 88%, var(--yz-bg));
  overflow: hidden;
}
.gp-backdrop {
  position: absolute;
  inset: 10px 24px 6px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.gp-backdrop i {
  display: block;
  border-radius: 3px;
}
.gp-bubble {
  align-self: flex-end;
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 44%;
  padding: 7px 10px;
  border-radius: 10px 10px 3px 10px;
  background: color-mix(in srgb, var(--yz-accent-soft) 78%, var(--yz-subtle));
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--yz-accent) 18%, transparent);
}
.gp-bubble i {
  height: 5px;
  width: 82%;
  background: color-mix(in srgb, var(--yz-accent) 55%, var(--yz-text));
}
.gp-bubble i.short {
  width: 48%;
  opacity: 0.65;
}
.gp-reply {
  display: flex;
  align-items: flex-end;
  gap: 14px;
  margin-top: 2px;
}
.gp-bars {
  display: flex;
  align-items: flex-end;
  gap: 6px;
  height: 46px;
  padding: 6px 8px;
  border-radius: var(--yz-radius);
  background: color-mix(in srgb, var(--yz-panel) 80%, transparent);
  border: 1px solid var(--yz-border);
}
.gp-bars i {
  width: 12px;
  border-radius: 3px 3px 1px 1px;
}
.gp-bars .b1 {
  height: 22px;
  background: var(--yz-accent);
}
.gp-bars .b2 {
  height: 34px;
  background: var(--yz-warning);
}
.gp-bars .b3 {
  height: 28px;
  background: var(--yz-info);
}
.gp-lines {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-bottom: 6px;
}
.gp-lines i {
  height: 6px;
  width: 92%;
  background: var(--yz-border-strong);
}
.gp-lines i.mid {
  width: 68%;
  background: color-mix(in srgb, var(--yz-text) 45%, transparent);
}
.gp-lines i.accent {
  width: 54%;
  background: color-mix(in srgb, var(--yz-accent) 62%, transparent);
}

.gp-composer {
  --gp-sheen-top: rgba(255, 255, 255, calc(0.78 * var(--yz-composer-light, 0.65)));
  --gp-sheen-mid: rgba(255, 255, 255, calc(0.2 * var(--yz-composer-light, 0.65)));
  --gp-edge-top: rgba(255, 255, 255, calc(0.94 * var(--yz-composer-light, 0.65)));
  --gp-edge-bottom: rgba(255, 255, 255, calc(0.42 * var(--yz-composer-light, 0.65)));
  --gp-border: color-mix(in srgb, var(--yz-border-strong) 62%, rgba(255, 255, 255, 0.85));
  --gp-shadow-tight: rgba(23, 32, 42, calc(0.08 * var(--yz-composer-light, 0.65)));
  --gp-shadow-ambient: rgba(23, 32, 42, calc(0.14 * var(--yz-composer-light, 0.65)));
  position: absolute;
  left: 34px;
  right: 34px;
  bottom: 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px 10px 8px 12px;
  border-radius: var(--yz-radius-xl);
  border: 1px solid var(--yz-border-strong);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow);
  transition:
    background 160ms,
    border-color 160ms,
    box-shadow 160ms;
}
:global(:root[data-theme='dark']) .gp-composer {
  --gp-sheen-top: rgba(255, 255, 255, calc(0.13 * var(--yz-composer-light, 0.65)));
  --gp-sheen-mid: rgba(255, 255, 255, calc(0.03 * var(--yz-composer-light, 0.65)));
  --gp-edge-top: rgba(255, 255, 255, calc(0.25 * var(--yz-composer-light, 0.65)));
  --gp-edge-bottom: rgba(255, 255, 255, calc(0.07 * var(--yz-composer-light, 0.65)));
  --gp-border: color-mix(in srgb, var(--yz-border-strong) 68%, rgba(255, 255, 255, 0.24));
  --gp-shadow-tight: rgba(0, 0, 0, calc(0.32 * var(--yz-composer-light, 0.65)));
  --gp-shadow-ambient: rgba(0, 0, 0, calc(0.46 * var(--yz-composer-light, 0.65)));
}
.gp-composer.active {
  background:
    linear-gradient(
      162deg,
      var(--gp-sheen-top) 0%,
      var(--gp-sheen-mid) 34%,
      transparent 68%,
      color-mix(in srgb, var(--yz-accent) var(--yz-composer-accent-sheen, 3%), transparent) 100%
    ),
    color-mix(in srgb, var(--yz-panel) var(--yz-composer-fill, 70%), transparent);
  backdrop-filter: blur(var(--yz-composer-blur, 8px)) saturate(var(--yz-composer-saturate, 139%));
  -webkit-backdrop-filter: blur(var(--yz-composer-blur, 8px))
    saturate(var(--yz-composer-saturate, 139%));
  border-color: var(--gp-border);
  box-shadow:
    inset 0 1px 0 var(--gp-edge-top),
    inset 0 1px 12px -2px var(--gp-sheen-mid),
    inset 0 -1px 0 var(--gp-edge-bottom),
    0 2px 6px -1px var(--gp-shadow-tight),
    0 12px 28px -6px var(--gp-shadow-ambient),
    0 4px 16px -4px
      color-mix(in srgb, var(--yz-accent) var(--yz-composer-accent-shadow, 6.5%), transparent);
}
.gp-text {
  display: block;
  width: 44%;
  height: 6px;
  border-radius: 3px;
  background: var(--yz-muted);
  opacity: 0.7;
}
.gp-bar {
  display: flex;
  align-items: center;
  gap: 6px;
}
.gp-bar i {
  display: block;
}
.gp-dot {
  width: 11px;
  height: 11px;
  border-radius: 4px;
  background: var(--yz-border-strong);
}
.gp-spacer {
  flex: 1;
}
.gp-send {
  width: 18px;
  height: 18px;
  border-radius: 6px;
  background: var(--yz-primary);
}

.glass-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 6px 6px;
}
.glass-name {
  flex: 1;
  font-weight: 500;
  color: var(--yz-text);
}
.glass-reset {
  width: 22px;
  height: 22px;
}
.glass-reset.hidden {
  visibility: hidden;
}

.glass-sliders {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 4px 6px 0;
  border-top: 1px solid var(--yz-border);
  transition: opacity 0.14s;
}
.glass-sliders.disabled {
  opacity: 0.45;
}
.glass-row {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr) 54px;
  align-items: center;
  gap: 14px;
  height: 32px;
}
.glass-label {
  font-size: var(--yz-fs-sm);
  color: var(--yz-muted);
  white-space: nowrap;
}
.glass-row .el-slider {
  --el-slider-button-size: 15px;
}
.glass-row :deep(.el-slider__stop) {
  width: 2px;
  height: 10px;
  top: -3px;
  border-radius: 1px;
  background: var(--yz-border-strong);
  transform: translateX(-50%);
}
.glass-value {
  text-align: right;
  font-size: var(--yz-fs);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--yz-text);
}
.glass-value small {
  margin-left: 2px;
  font-size: var(--yz-fs-xs);
  font-weight: 500;
  color: var(--yz-muted);
}
</style>
