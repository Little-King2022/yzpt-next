<script setup lang="ts">
import { computed, ref } from 'vue'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { fullTime, messageTime, useNow } from './time'

const props = defineProps<{ time?: string | null; text: string; editable?: boolean; canEdit?: boolean }>()
const emit = defineEmits<{ edit: [] }>()
const clock = useNow()
const label = computed(() => messageTime(props.time, clock.value))
const copied = ref(false)
async function copy() {
  await navigator.clipboard.writeText(props.text)
  copied.value = true
  setTimeout(() => (copied.value = false), 1400)
}
</script>
<template>
  <div class="message-meta">
    <time v-if="label" :datetime="time || undefined" :title="fullTime(time)">{{ label }}</time>
    <button type="button" class="agent-icon-button small" :aria-label="t(copied ? 'copied' : 'copy')" :title="t(copied ? 'copied' : 'copy')" @click="copy">
      <Icon :name="copied ? 'checkmark' : 'copy'" :size="14" />
    </button>
    <button v-if="editable" type="button" class="agent-icon-button small" :disabled="!canEdit" :aria-label="t('edit')" :title="t('edit')" @click="emit('edit')">
      <Icon name="edit" :size="14" />
    </button>
  </div>
</template>
