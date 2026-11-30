<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { useCommands } from '../app/commands'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSegmented from '../ui/YSegmented.vue'
import YSwitch from '../ui/YSwitch.vue'
import DisplayScaleSettings from './DisplayScaleSettings.vue'
import ComposerGlassSettings from './ComposerGlassSettings.vue'
import type { MotionPreference } from '../app/motion'
import {
  fonts,
  preloadFonts,
  styles,
  type Appearance,
  type ChatFontId,
  type FontId,
} from '../app/appearance'

const store = useWorkbench(),
  commands = useCommands()
const current = computed(() => store.appearance)
const kinds: Record<string, TextKey> = {
  sans: 'fontKindSans',
  serif: 'fontKindSerif',
  script: 'fontKindScript',
}
const uiFonts = fonts.filter((font) => !font.chatOnly)
function set(patch: Partial<Appearance>) {
  void store.perform(() => store.setAppearance(patch))
}
onMounted(preloadFonts)
const themes = computed(() => [
  { value: 'light', label: t('themeLight'), icon: 'weather_sunny' },
  { value: 'dark', label: t('themeDark'), icon: 'weather_moon' },
])
const motionOptions = [
  { value: 'full', label: t('motionFull') },
  { value: 'system', label: t('motionSystem') },
  { value: 'reduced', label: t('motionReduced') },
]
function setTheme(theme: 'light' | 'dark') {
  if (store.theme !== theme) void commands.execute('system.theme')
}
</script>
<template>
  <div class="appearance-settings">
    <section>
      <h3>{{ t('appearanceStyle') }}</h3>
      <div class="style-options" role="radiogroup" :aria-label="t('appearanceStyle')">
        <button
          v-for="item in styles"
          :key="item.id"
          role="radio"
          class="style-option"
          :class="{ active: current.style === item.id }"
          :aria-checked="current.style === item.id"
          :data-style-preview="item.id"
          @click="set({ style: item.id })"
        >
          <span class="style-preview" aria-hidden="true">
            <i class="p-rail" /><i class="p-canvas"><b /><b /><b class="p-primary" /></i>
          </span>
          <span class="style-label">
            {{ t(item.label) }}
            <Icon v-if="current.style === item.id" name="checkmark_circle" :size="16" />
          </span>
        </button>
      </div>
    </section>
    <section>
      <h3>{{ t('themeMode') }}</h3>
      <YSegmented
        :model-value="store.theme"
        :options="themes"
        :aria-label="t('themeMode')"
        @change="(value) => setTheme(value as 'light' | 'dark')"
      />
    </section>
    <section>
      <h3>{{ t('motionEffects') }}</h3>
      <YSegmented
        :model-value="current.motion"
        :options="motionOptions"
        :aria-label="t('motionEffects')"
        @change="(value) => set({ motion: value as MotionPreference })"
      />
    </section>
    <section>
      <YSwitch
        :model-value="current.showPet"
        :label="t('showPet')"
        @change="(showPet) => set({ showPet })"
      />
    </section>
    <section>
      <h3>{{ t('displayScale') }}</h3>
      <DisplayScaleSettings />
    </section>
    <section>
      <h3>{{ t('composerSurface') }}</h3>
      <ComposerGlassSettings />
    </section>
    <section>
      <h3>{{ t('interfaceFont') }}</h3>
      <div class="font-options" role="radiogroup" :aria-label="t('interfaceFont')">
        <button
          v-for="font in uiFonts"
          :key="font.id"
          role="radio"
          class="font-option"
          :class="{ active: current.uiFont === font.id }"
          :aria-checked="current.uiFont === font.id"
          @click="set({ uiFont: font.id as FontId })"
        >
          <span class="font-sample" :style="{ fontFamily: font.family }">{{
            t('fontSample')
          }}</span>
          <span class="font-meta">
            <span>{{ t(font.label) }}</span>
            <span class="font-kind">{{ t(kinds[font.kind]) }}</span>
          </span>
        </button>
      </div>
    </section>
    <section>
      <h3>{{ t('conversationFont') }}</h3>
      <div class="font-options" role="radiogroup" :aria-label="t('conversationFont')">
        <button
          role="radio"
          class="font-option"
          :class="{ active: current.chatFont === 'inherit' }"
          :aria-checked="current.chatFont === 'inherit'"
          @click="set({ chatFont: 'inherit' })"
        >
          <span class="font-sample" :style="{ fontFamily: 'var(--yz-font)' }">{{
            t('fontSample')
          }}</span>
          <span class="font-meta"
            ><span>{{ t('fontInherit') }}</span></span
          >
        </button>
        <button
          v-for="font in fonts"
          :key="font.id"
          role="radio"
          class="font-option"
          :class="{ active: current.chatFont === font.id }"
          :aria-checked="current.chatFont === font.id"
          @click="set({ chatFont: font.id as ChatFontId })"
        >
          <span class="font-sample" :style="{ fontFamily: font.family }">{{
            t('fontSample')
          }}</span>
          <span class="font-meta">
            <span>{{ t(font.label) }}</span>
            <span class="font-kind">{{ t(kinds[font.kind]) }}</span>
          </span>
        </button>
      </div>
    </section>
  </div>
</template>
<style scoped>
.appearance-settings {
  display: flex;
  flex-direction: column;
  gap: 26px;
  max-width: 720px;
}
h3 {
  font-size: var(--yz-fs);
  font-weight: 600;
  margin: 0 0 10px;
}
.style-options {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.style-option,
.font-option {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-panel);
  cursor: pointer;
  text-align: left;
  transition:
    border-color 0.12s,
    box-shadow 0.12s;
}
.style-option:hover,
.font-option:hover {
  border-color: var(--yz-border-strong);
}
.style-option.active,
.font-option.active {
  border-color: var(--yz-accent);
  box-shadow: 0 0 0 1px var(--yz-accent);
}
.style-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 4px 2px;
  font-weight: 500;
  color: var(--yz-text);
}
.style-label .icon {
  color: var(--yz-accent);
}
/* Each preview hard-codes its own style's palette so all three read side by side. */
.style-preview {
  display: flex;
  height: 78px;
  border-radius: var(--yz-radius);
  overflow: hidden;
  border: 1px solid var(--yz-border);
}
.style-preview i {
  display: block;
}
.p-rail {
  width: 32%;
}
.p-canvas {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
}
.p-canvas b {
  display: block;
  height: 6px;
  border-radius: 3px;
  width: 70%;
}
.p-canvas b + b {
  width: 46%;
}
.p-canvas .p-primary {
  margin-top: auto;
  align-self: flex-end;
  width: 30%;
  height: 12px;
  border-radius: 4px;
}
[data-style-preview='mineral'] .p-rail {
  background: #eceef1;
}
[data-style-preview='mineral'] .p-canvas {
  background: #ffffff;
}
[data-style-preview='mineral'] .p-canvas b {
  background: #e1e4e9;
}
[data-style-preview='mineral'] .p-canvas .p-primary {
  background: #0f5c4a;
}
[data-style-preview='ink'] .p-rail {
  background: #15302a;
}
[data-style-preview='ink'] .p-canvas {
  background: #fafbfa;
}
[data-style-preview='ink'] .p-canvas b {
  background: #dfe5e2;
}
[data-style-preview='ink'] .p-canvas .p-primary {
  background: #1a6f53;
}
[data-style-preview='graphite'] .p-rail {
  background: #efefee;
}
[data-style-preview='graphite'] .p-canvas {
  background: #ffffff;
}
[data-style-preview='graphite'] .p-canvas b {
  background: #e2e2df;
}
[data-style-preview='graphite'] .p-canvas b:first-child {
  background: linear-gradient(90deg, #b5543a, #d9a441 45%, #4f9a3e);
}
[data-style-preview='graphite'] .p-canvas .p-primary {
  background: #1f262c;
}
.font-options {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 10px;
}
.font-option {
  padding: 12px 12px 10px;
  gap: 10px;
}
.font-sample {
  font-size: 17px;
  line-height: 1.3;
  color: var(--yz-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.font-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--yz-fs-sm);
  color: var(--yz-muted);
}
.font-kind {
  flex: none;
  white-space: nowrap;
  font-size: var(--yz-fs-xs);
  padding: 0 6px;
  border-radius: var(--yz-radius-sm);
  background: var(--yz-hover);
}
</style>
