<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  ComboboxAnchor,
  ComboboxContent,
  ComboboxInput,
  ComboboxItem,
  ComboboxItemIndicator,
  ComboboxPortal,
  ComboboxRoot,
  ComboboxTrigger,
  ComboboxViewport,
} from 'reka-ui'
import Icon from '../app/Icon.vue'
import { format } from '../app/i18n'
import { popoverHost } from './layers'
import type { SelectOption } from './YSelect.vue'

/**
 * Searchable select. Filtering is done here (or by the caller through `search` for remote
 * lists); `allowCreate` offers the typed text as a value of its own.
 */
const props = withDefaults(
  defineProps<{
    modelValue: string | null | undefined
    options: SelectOption<string>[]
    ariaLabel?: string
    placeholder?: string
    width?: string
    disabled?: boolean
    allowCreate?: boolean
    /** The caller filters (remote search); local filtering is skipped. */
    remote?: boolean
  }>(),
  { ariaLabel: undefined, placeholder: undefined, width: undefined },
)
const emit = defineEmits<{
  'update:modelValue': [value: string]
  change: [value: string]
  search: [query: string]
}>()
const query = ref('')
const labelOf = (value: unknown) =>
  props.options.find((option) => option.value === value)?.label ?? (value ? String(value) : '')
const visible = computed(() => {
  const term = query.value.trim().toLowerCase()
  if (props.remote || !term || term === labelOf(props.modelValue).toLowerCase()) return props.options
  return props.options.filter((option) => option.label.toLowerCase().includes(term))
})
const created = computed(() => {
  const term = query.value.trim()
  return props.allowCreate && term && !props.options.some((option) => option.value === term)
    ? term
    : ''
})
let timer: ReturnType<typeof setTimeout> | undefined
watch(query, (value) => {
  if (!props.remote) return
  clearTimeout(timer)
  timer = setTimeout(() => emit('search', value), 180)
})
function choose(value: unknown) {
  if (typeof value !== 'string' || value === props.modelValue) return
  emit('update:modelValue', value)
  emit('change', value)
}
const wrap = ref<HTMLElement>(),
  host = ref<HTMLElement | string>('body')
onMounted(() => (host.value = popoverHost(wrap.value)))
</script>
<template>
  <span ref="wrap" class="y-select-wrap" :style="width ? { width } : undefined">
    <ComboboxRoot
      :model-value="modelValue ?? undefined"
      :disabled="disabled"
      ignore-filter
      open-on-click
      @update:model-value="choose"
    >
      <ComboboxAnchor class="y-select y-combobox">
        <ComboboxInput
          v-model="query"
          class="y-combobox-input"
          :aria-label="ariaLabel"
          :placeholder="placeholder"
          :display-value="labelOf"
        />
        <ComboboxTrigger class="y-select-chevron" tabindex="-1">
          <Icon name="chevron_down" :size="12" />
        </ComboboxTrigger>
      </ComboboxAnchor>
      <ComboboxPortal :to="host">
        <ComboboxContent
          class="y-popover y-select-content"
          position="popper"
          :side-offset="4"
          align="start"
        >
          <ComboboxViewport class="y-select-viewport">
            <ComboboxItem
              v-for="option in visible"
              :key="option.value"
              :value="option.value"
              :disabled="option.disabled"
              class="y-menu-item"
            >
              <Icon v-if="option.icon" :name="option.icon" :size="15" />
              <span>{{ option.label }}</span>
              <span v-if="option.badge" class="y-menu-badge">{{ option.badge }}</span>
              <span v-if="option.hint" class="y-menu-hint">{{ option.hint }}</span>
              <ComboboxItemIndicator class="y-menu-check">
                <Icon name="checkmark" :size="14" />
              </ComboboxItemIndicator>
            </ComboboxItem>
            <ComboboxItem v-if="created" :value="created" class="y-menu-item">
              <Icon name="add" :size="15" />
              <span>{{ format('useValue', created) }}</span>
            </ComboboxItem>
            <div v-if="!visible.length && !created" class="y-menu-empty">—</div>
          </ComboboxViewport>
        </ComboboxContent>
      </ComboboxPortal>
    </ComboboxRoot>
  </span>
</template>
