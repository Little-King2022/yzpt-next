<script setup lang="ts">
import {
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogOverlay,
  AlertDialogPortal,
  AlertDialogRoot,
  AlertDialogTitle,
} from 'reka-ui'
import { confirmState, settleConfirm } from '../app/confirm'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { computed } from 'vue'

const description = computed(() => {
  const current = confirmState.current
  return current?.title && current.message !== current.title ? current.message : ''
})

function openChange(open: boolean) {
  if (!open && confirmState.current) settleConfirm(false)
}
</script>
<template>
  <AlertDialogRoot :open="confirmState.open" @update:open="openChange">
    <AlertDialogPortal>
      <AlertDialogOverlay class="y-overlay confirm-overlay" />
      <AlertDialogContent
        v-if="confirmState.current"
        class="y-dialog confirm-dialog"
        :class="{ danger: confirmState.current.danger }"
        v-bind="description ? {} : { 'aria-describedby': undefined }"
        @open-auto-focus.prevent="
          ($event.target as HTMLElement)?.querySelector<HTMLElement>('.confirm-primary')?.focus()
        "
      >
        <div class="confirm-body">
          <span
            v-if="confirmState.current.type === 'warning' || confirmState.current.danger"
            class="confirm-mark"
          >
            <Icon :name="confirmState.current.danger ? 'delete' : 'warning'" :size="18" />
          </span>
          <div class="confirm-text">
            <AlertDialogTitle class="y-dialog-title">{{
              confirmState.current.title || confirmState.current.message
            }}</AlertDialogTitle>
            <AlertDialogDescription v-if="description" class="confirm-message">
              {{ description }}
            </AlertDialogDescription>
          </div>
        </div>
        <footer class="y-dialog-foot">
          <button type="button" class="button" @click="settleConfirm(false)">
            {{ confirmState.current.cancelButtonText || t('cancel') }}
          </button>
          <button
            type="button"
            class="button primary confirm-primary"
            :class="{ danger: confirmState.current.danger }"
            @click="settleConfirm(true)"
          >
            {{ confirmState.current.confirmButtonText || t('confirm') }}
          </button>
        </footer>
      </AlertDialogContent>
    </AlertDialogPortal>
  </AlertDialogRoot>
</template>
