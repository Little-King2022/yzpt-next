<script setup lang="ts">
import { computed, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { useDialogLayer } from '../ui/layers'

const props = withDefaults(
  defineProps<{
    name: string | string[]
    title: string
    icon?: string
    width?: string
    busy?: boolean
    submitLabel?: string
    canSubmit?: boolean
    hideFooter?: boolean
  }>(),
  { icon: '', width: '480px', busy: false, submitLabel: '', canSubmit: true, hideFooter: false },
)
const emit = defineEmits<{ open: [name: string]; submit: [] }>()
const store = useWorkbench()
const names = computed(() => (Array.isArray(props.name) ? props.name : [props.name]))
const visible = computed(() => !!store.dialog && names.value.includes(store.dialog))
const { layer, canCloseOnEscape } = useDialogLayer(() => visible.value)
watch(
  visible,
  (value) => {
    if (value) emit('open', store.dialog!)
  },
  { immediate: true },
)
function close() {
  if (visible.value) store.dialog = null
}
</script>
<template>
  <el-dialog
    :model-value="visible"
    :z-index="layer"
    :close-on-press-escape="canCloseOnEscape"
    :width="width"
    :close-on-click-modal="false"
    class="app-dialog"
    append-to-body
    @close="close"
  >
    <template #header>
      <div class="dialog-title">
        <span v-if="icon" class="dialog-icon"><Icon :name="icon" :size="18" /></span>
        <span>{{ title }}</span>
      </div>
    </template>
    <form class="dialog-form" @submit.prevent="canSubmit && !busy && emit('submit')">
      <slot />
      <button type="submit" hidden />
    </form>
    <template v-if="!hideFooter" #footer>
      <div class="dialog-footer">
        <slot name="footer-start" />
        <span class="spacer" />
        <button class="button" type="button" @click="close">{{ t('cancel') }}</button>
        <button
          class="button primary"
          type="button"
          :disabled="!canSubmit || busy"
          @click="emit('submit')"
        >
          <span v-if="busy" class="spinner small" />{{ submitLabel || t('save') }}
        </button>
      </div>
    </template>
  </el-dialog>
</template>
