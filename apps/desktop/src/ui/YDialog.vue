<script setup lang="ts">
import {
  DialogClose,
  DialogContent,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
  VisuallyHidden,
} from 'reka-ui'
import Icon from '../app/Icon.vue'
import { t } from '../app/i18n'
import { keepForFloatingUi, useDialogLayer } from './layers'

const open = defineModel<boolean>('open', { required: true })
const emit = defineEmits<{ closeAutoFocus: [event: Event] }>()
const { layer, onEscapeKeyDown } = useDialogLayer(() => open.value)
withDefaults(
  defineProps<{ title: string; width?: string; hideTitle?: boolean; bare?: boolean; contentClass?: string }>(),
  { width: '440px', contentClass: '' },
)
</script>
<template>
  <DialogRoot v-model:open="open">
    <DialogPortal>
      <DialogOverlay class="y-overlay" :style="{ zIndex: layer }" />
      <DialogContent
        class="y-dialog"
        :class="[contentClass, { bare }]"
        :style="{ width: `min(${width}, calc(100vw - 48px))`, zIndex: layer + 1 }"
        :aria-describedby="undefined"
        @interact-outside="keepForFloatingUi"
        @escape-key-down="onEscapeKeyDown"
        @close-auto-focus="emit('closeAutoFocus', $event)"
      >
        <VisuallyHidden v-if="hideTitle" as-child><DialogTitle>{{ title }}</DialogTitle></VisuallyHidden>
        <header v-else class="y-dialog-head">
          <DialogTitle class="y-dialog-title">{{ title }}</DialogTitle>
          <DialogClose class="icon-button" :aria-label="t('close')" :title="t('close')">
            <Icon name="dismiss" :size="16" />
          </DialogClose>
        </header>
        <slot />
        <footer v-if="$slots.footer" class="y-dialog-foot"><slot name="footer" /></footer>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
