<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { PopoverRoot, PopoverTrigger, PopoverPortal, PopoverContent, PopoverArrow } from 'reka-ui'
import { useWorkbenchMode } from '../stores/mode'
import { useWorkbench } from '../stores/workbench'
import { useBot } from '../stores/bot'
import { format, t } from '../app/i18n'
import { showContextMenu, contextMenu } from '../app/contextMenu'
import Icon from '../app/Icon.vue'
import BotSprite from './BotSprite.vue'
import BotQuickChat from './BotQuickChat.vue'
import { useBotActivity } from './activity'
import { useClassicPetPosition } from './classicPetPosition'
import { useQuickChatSize } from './quickChatSize'

defineProps<{ compact?: boolean }>()
const workbench = useWorkbench(), mode = useWorkbenchMode(), bot = useBot(), activity = useBotActivity()
const open = ref(false)
const dock = ref<HTMLElement>()
const quickChat = ref<InstanceType<typeof BotQuickChat>>()
const classic = computed(() => mode.mode === 'classic')
const placement = useClassicPetPosition(dock, classic)
const { floating, dragging, style } = placement
const sizing = useQuickChatSize()
const { left: resizeLeft, above, style: sizeStyle } = sizing
const startVoice = ref(false)
watch(open, show => {
  if (show && classic.value && dock.value) sizing.prepare(dock.value.querySelector('.pet-button')!)
  if (!show) startVoice.value = false
}, { flush: 'sync' })
watch(dragging, moving => { if (moving) open.value = false })
const motionText = { idle: 'petIdle', thinking: 'petThinking', working: 'petWorking', completed: 'completed' } as const
watch(() => mode.mode, () => { open.value = false })
function openChat() {
  open.value = false
  void workbench.perform(bot.showConversation)
}
function openTasks() {
  open.value = false
  workbench.openDocument('tasks')
}
function more(event: MouseEvent) {
  if (!classic.value) return
  open.value = false
  showContextMenu(event, [
    !workbench.workspace.path && !floating.value && { label: t('botQuickChat'), icon: 'chat', run: () => { open.value = true } },
    { label: t('botFullChatShort'), icon: 'open', run: openChat },
    !!workbench.workspace.path && { label: t('tasks'), icon: 'task_list_square_ltr', run: openTasks },
    { label: t('voiceInput'), icon: 'mic', run: () => { startVoice.value = true; open.value = true } },
    floating.value && { label: t('petDockAgain'), icon: 'arrow_undo', run: placement.reset },
  ], bot.botTitle, 'toolbar')
}
function focusChat(event: Event) {
  if (!classic.value) return
  event.preventDefault()
  void nextTick(() => {
    quickChat.value?.focus()
    if (startVoice.value) {
      startVoice.value = false
      quickChat.value?.voice()
    }
  })
}
</script>

<template>
  <Teleport to="body" :disabled="!floating">
  <div ref="dock" class="classic-bot-dock" :class="{ compact: compact && !floating, floating, draggable: classic, dragging }"
    :style="style" @pointerdown="placement.down" @click.capture="placement.click">
    <PopoverRoot v-model:open="open">
      <PopoverTrigger as-child>
        <BotSprite :motion="activity.motion" :dragging="dragging" :aria-label="bot.botTitle" :title="bot.botTitle" @contextmenu="more" />
      </PopoverTrigger>
      <PopoverPortal>
        <PopoverContent class="y-popover bot-card" :class="{ 'quick-chat': classic, 'quick-sized': classic && sizeStyle }"
          :style="classic ? sizeStyle : undefined" :side="classic && !above ? 'bottom' : 'top'"
          :align="classic ? (resizeLeft ? 'end' : 'start') : 'center'" :side-offset="6" :collision-padding="12"
          :aria-label="bot.botTitle" @open-auto-focus="focusChat" @close-auto-focus="event => { if (contextMenu.open) event.preventDefault() }">
          <div class="bot-card-heading">
            <strong>{{ bot.botTitle }}</strong>
            <span v-if="!classic">{{ t(motionText[activity.motion]) }}</span>
            <button v-if="classic" type="button" class="quick-full" :aria-label="t('botFullChat')" :title="t('botFullChat')" @click="openChat">
              <Icon name="open" :size="15" />
            </button>
          </div>
          <template v-if="classic">
            <BotQuickChat ref="quickChat" />
            <button type="button" class="quick-resize" :class="{ left: resizeLeft }"
              :aria-label="t('petResizeChat')" :title="t('petResizeChat')" @pointerdown="sizing.down" @pointermove="sizing.move"
              @lostpointercapture="sizing.end" @keydown="sizing.key" @dblclick="sizing.reset" />
            <PopoverArrow class="quick-chat-tail" :width="12" :height="5" />
          </template>
          <template v-else>
            <div v-if="activity.title && activity.title !== bot.botTitle" class="bot-task-title">{{ activity.title }}</div>
            <button type="button" class="y-menu-item" @click="openChat"><Icon name="chat" :size="16" />{{ format('petChat', bot.botTitle) }}</button>
          </template>
        </PopoverContent>
      </PopoverPortal>
    </PopoverRoot>
  </div>
  </Teleport>
</template>

<style scoped>
.classic-bot-dock { display: flex; justify-content: flex-start; flex: none; padding: 3px 14px 5px; }
.classic-bot-dock.compact { --pet-width: 23px; padding: 0 6px; }
.classic-bot-dock.floating { position: fixed; z-index: 25; width: max-content; padding: 0; -webkit-app-region: no-drag; }
.classic-bot-dock.draggable .pet-button { cursor: grab; touch-action: none; }
.classic-bot-dock.dragging .pet-button { cursor: grabbing; }
</style>

<style>
/* Reka teleports the popover surface outside the dock. */
.bot-card { min-width: 184px; max-width: 280px; padding: 6px; }
.bot-card.quick-chat {
  animation-name: quick-chat-in;
  display: flex;
  flex-direction: column;
  -webkit-app-region: no-drag;
  box-sizing: border-box;
  width: min(204px, calc(100vw - 24px));
  min-width: 0;
  max-width: calc(100vw - 24px);
  max-height: min(calc(100vh - 24px), var(--reka-popover-content-available-height, 100vh));
  padding: 10px;
  overflow: visible;
  border: 1px solid color-mix(in srgb, var(--yz-border) 65%, transparent);
  border-radius: 16px;
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow);
}
@keyframes quick-chat-in { from { opacity: 0; } }
.bot-card.quick-chat:not(:has(.quick-history)) { width: min(184px, calc(100vw - 24px)); }
.quick-chat .bot-card-heading, .quick-chat .quick-composer { flex: none; }
.quick-sized .quick-history { flex: 1; min-height: 0; max-height: none; }
.quick-sized .quick-composer { margin-top: auto; }
.quick-resize {
  position: absolute; bottom: 0; right: 0; width: 15px; height: 15px; padding: 0;
  background: transparent; border: 0; touch-action: none; cursor: nwse-resize;
}
.quick-resize::after {
  content: ''; display: block; width: 8px; height: 8px; margin: auto; color: var(--yz-faint);
  background: linear-gradient(135deg, transparent 46%, currentColor 48% 56%, transparent 58% 72%, currentColor 74% 82%, transparent 84%);
}
.quick-resize:hover::after, .quick-resize:focus-visible::after { color: var(--yz-accent); }
.quick-resize.left { right: auto; left: 0; scale: -1 1; cursor: nesw-resize; }
.quick-chat[data-side='top'] .quick-resize { top: 0; bottom: auto; scale: 1 -1; cursor: nesw-resize; }
.quick-chat[data-side='top'] .quick-resize.left { scale: -1 -1; cursor: nwse-resize; }
.quick-chat-tail { fill: var(--yz-panel); filter: drop-shadow(0 1px 0 var(--yz-border)); }
.quick-chat .bot-card-heading { justify-content: flex-start; gap: 6px; margin: 0 1px 7px; }
.quick-chat .bot-card-heading strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bot-card .quick-full {
  display: grid; flex: none; place-items: center; margin-left: auto; width: 24px; height: 24px;
  padding: 0; border: 0; border-radius: var(--yz-radius); background: transparent; color: var(--yz-muted); cursor: pointer;
}
.bot-card .quick-full:hover { color: var(--yz-accent); }
.bot-card-heading { display: flex; align-items: center; justify-content: space-between; gap: 18px; margin: 4px 6px 8px; }
.bot-card-heading > span, .bot-task-title { color: var(--yz-muted); font-size: var(--yz-fs-sm); }
.bot-task-title { margin: 0 6px 8px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bot-card .y-menu-item { width: 100%; border: 0; background: transparent; color: var(--yz-text); font: inherit; }
.bot-card .y-menu-item:hover, .bot-card .y-menu-item:focus-visible { background: var(--yz-hover); }
</style>
