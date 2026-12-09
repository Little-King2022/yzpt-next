<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  DialogClose,
  DialogContent,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
  TabsContent,
  TabsList,
  TabsRoot,
  TabsTrigger,
} from 'reka-ui'
import { useSettingsDialog, type SettingsTab } from '../stores/settings'
import { keepForFloatingUi, useDialogLayer } from '../ui/layers'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import ModelSettings from './ModelSettings.vue'
import McpServerSettings from './McpServerSettings.vue'
import SpeechSettings from './SpeechSettings.vue'
import BotSettings from '../bot/BotSettings.vue'
import WeChatChannelCard from '../bot/WeChatChannelCard.vue'
import MemoryManager from '../agentic/MemoryManager.vue'
import AppearanceSettings from './AppearanceSettings.vue'
import RuntimeSettings from './RuntimeSettings.vue'
import AboutSettings from './AboutSettings.vue'

const dialog = useSettingsDialog()
const { layer, onEscapeKeyDown } = useDialogLayer(() => dialog.open)
const pages: { id: SettingsTab; label: TextKey; icon: string }[] = [
  { id: 'bot', label: 'personalBot', icon: 'sparkle' },
  { id: 'channels', label: 'botChannels', icon: 'wechat' },
  { id: 'model', label: 'settingsModel', icon: 'wand' },
  { id: 'mcp-server', label: 'settingsMcpServer', icon: 'plug_connected' },
  { id: 'speech', label: 'voiceInput', icon: 'mic' },
  { id: 'memory', label: 'agenticMemory', icon: 'brain_circuit' },
  { id: 'appearance', label: 'appearance', icon: 'paint_brush' },
  { id: 'general', label: 'settingsGeneral', icon: 'settings' },
  { id: 'about', label: 'about', icon: 'info' },
]
const current = computed(() => pages.find((page) => page.id === dialog.tab) ?? pages[0])
const visited = ref(new Set<SettingsTab>())
watch(
  () => [dialog.open, dialog.tab] as const,
  ([open, tab]) => {
    if (!open) visited.value = new Set()
    else visited.value = new Set([...visited.value, tab])
  },
  { immediate: true },
)
function select(value: string | number) {
  dialog.tab = value as SettingsTab
}
</script>
<template>
  <DialogRoot v-model:open="dialog.open">
    <DialogPortal>
      <DialogOverlay class="y-overlay" :style="{ zIndex: layer }" />
      <DialogContent
        class="y-dialog bare settings-dialog"
        :style="{ zIndex: layer + 1 }"
        :aria-describedby="undefined"
        @interact-outside="keepForFloatingUi"
        @escape-key-down="onEscapeKeyDown"
      >
        <TabsRoot
          class="settings-shell"
          orientation="vertical"
          :model-value="dialog.tab"
          @update:model-value="select"
        >
          <nav class="settings-nav">
            <DialogTitle class="settings-title">{{ t('settings') }}</DialogTitle>
            <TabsList class="settings-tabs" :aria-label="t('settings')">
              <TabsTrigger
                v-for="page in pages"
                :key="page.id"
                :value="page.id"
                class="settings-tab"
              >
                <Icon :name="page.icon" :size="16" />{{ t(page.label) }}
              </TabsTrigger>
            </TabsList>
          </nav>
          <section class="settings-page">
            <header class="settings-head">
              <h2>{{ t(current.label) }}</h2>
              <span v-if="dialog.dirtyPages.includes(dialog.tab)" class="chip">{{
                t('unsaved')
              }}</span>
              <DialogClose class="agent-icon-button" :aria-label="t('close')" :title="t('close')" :disabled="!!dialog.savingPages.length">
                <Icon name="dismiss" :size="16" />
              </DialogClose>
            </header>
            <TabsContent
              v-for="page in pages"
              :key="page.id"
              :value="page.id"
              :force-mount="['bot', 'model', 'mcp-server', 'memory'].includes(page.id)"
              v-show="page.id === dialog.tab"
              class="settings-scroll"
              :class="{ 'settings-model-pane': page.id === 'model' }"
            >
              <template v-if="visited.has(page.id)">
                <BotSettings
                  v-if="page.id === 'bot'"
                  @dirty-change="dialog.markDirty('bot', $event)"
                  @saving-change="dialog.markSaving('bot', $event)"
                />
                <WeChatChannelCard v-else-if="page.id === 'channels'" />
                <ModelSettings
                  v-else-if="page.id === 'model'"
                  @dirty-change="dialog.markDirty('model', $event)"
                  @saving-change="dialog.markSaving('model', $event)"
                />
                <McpServerSettings
                  v-else-if="page.id === 'mcp-server'"
                  :active="dialog.open && dialog.tab === 'mcp-server'"
                  @dirty-change="dialog.markDirty('mcp-server', $event)"
                  @saving-change="dialog.markSaving('mcp-server', $event)"
                />
                <SpeechSettings v-else-if="page.id === 'speech'" />
                <MemoryManager
                  v-else-if="page.id === 'memory'"
                  @dirty-change="dialog.markDirty('memory', $event)"
                  @saving-change="dialog.markSaving('memory', $event)"
                />
                <AppearanceSettings v-else-if="page.id === 'appearance'" />
                <RuntimeSettings v-else-if="page.id === 'general'" />
                <AboutSettings v-else />
              </template>
            </TabsContent>
          </section>
        </TabsRoot>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
