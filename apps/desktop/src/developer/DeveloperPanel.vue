<script setup lang="ts">
import { watch } from 'vue'
import {
  DialogClose,
  DialogContent,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
} from 'reka-ui'
import { useDeveloper } from '../stores/developer'
import { useAgent } from '../stores/agent'
import { keepForFloatingUi, useDialogLayer } from '../ui/layers'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import DeveloperContent from './DeveloperContent.vue'
import './developer.css'

const developer = useDeveloper(),
  agent = useAgent()
const { layer, onEscapeKeyDown } = useDialogLayer(() => developer.open)
watch(
  () => developer.open,
  (open) => {
    // Start from the conversation in focus when nothing was picked yet.
    if (open && !developer.runId) developer.runId = agent.selectedId
  },
)
</script>
<template>
  <DialogRoot v-model:open="developer.open">
    <DialogPortal>
      <DialogOverlay class="y-overlay" :style="{ zIndex: layer }" />
      <DialogContent
        class="y-dialog bare developer-panel"
        :style="{ zIndex: layer + 1 }"
        :aria-describedby="undefined"
        data-testid="developer-panel"
        @interact-outside="keepForFloatingUi"
        @escape-key-down="onEscapeKeyDown"
      >
        <DeveloperContent :active="developer.open">
          <template #title>
            <DialogTitle class="dev-title"
              ><Icon name="bug" :size="16" />{{ t('developer') }}</DialogTitle
            >
          </template>
          <template #actions>
            <button
              class="icon-button"
              data-testid="dev-detach"
              :title="t('devDetach')"
              :aria-label="t('devDetach')"
              @click="developer.detach()"
            >
              <Icon name="open" :size="16" />
            </button>
            <DialogClose class="icon-button" :aria-label="t('close')" :title="t('close')">
              <Icon name="dismiss" :size="16" />
            </DialogClose>
          </template>
        </DeveloperContent>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
