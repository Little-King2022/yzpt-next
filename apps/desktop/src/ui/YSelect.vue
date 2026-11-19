<script setup lang="ts" generic="T extends string | number">
import { computed, onMounted, ref } from 'vue'
import {
  SelectContent,
  SelectIcon,
  SelectGroup,
  SelectLabel,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectPortal,
  SelectRoot,
  SelectTrigger,
  SelectValue,
  SelectViewport,
} from 'reka-ui'
import Icon from '../app/Icon.vue'
import { t } from '../app/i18n'
import { popoverHost } from './layers'

export interface SelectOption<V = string> {
  value: V
  label: string
  group?: { key: string; label: string }
  icon?: string
  /** Secondary text on the right of the option, such as an architecture or unit. */
  hint?: string
  /** Short status tag shown after the label. */
  badge?: string
  /** Colour ramp class drawn before the label (see `.ramp` in style.css). */
  ramp?: string
  disabled?: boolean
}
defineOptions({ inheritAttrs: false })
const props = withDefaults(
  defineProps<{
    modelValue: T | null | undefined
    options: SelectOption<string | number>[]
    ariaLabel?: string
    variant?: 'field' | 'ghost'
    disabled?: boolean
    placeholder?: string
    width?: string
    clearable?: boolean
  }>(),
  {
    variant: 'field',
    ariaLabel: undefined,
    placeholder: undefined,
    width: undefined,
  },
)
const emit = defineEmits<{
  'update:modelValue': [value: T]
  change: [value: T]
}>()

// Reka keys items by string and rejects empty ones; encode so '' and numbers stay distinct.
const key = (value: string | number) => `${typeof value}:${value}`
const selected = computed(() =>
  props.modelValue === null || props.modelValue === undefined ? undefined : key(props.modelValue),
)
const current = computed(() => props.options.find((option) => key(option.value) === selected.value))
const groups = computed(() => {
  const result: { key: string; label?: string; options: SelectOption<string | number>[] }[] = []
  for (const option of props.options) {
    const groupKey = option.group ? `group:${option.group.key}` : 'ungrouped'
    let group = result.find((item) => item.key === groupKey)
    if (!group) {
      group = { key: groupKey, label: option.group?.label, options: [] }
      result.push(group)
    }
    group.options.push(option)
  }
  return result
})
function choose(value: unknown) {
  const option = props.options.find((item) => key(item.value) === value)
  if (!option || option.value === props.modelValue) return
  emit('update:modelValue', option.value as T)
  emit('change', option.value as T)
}
// Clearing writes undefined; only clearable callers, whose models accept it, can trigger this.
function clear() {
  emit('update:modelValue', undefined as unknown as T)
  emit('change', undefined as unknown as T)
}
const wrap = ref<HTMLElement>(),
  host = ref<HTMLElement | string>('body')
onMounted(() => (host.value = popoverHost(wrap.value)))
</script>
<template>
  <span ref="wrap" class="y-select-wrap" :style="width ? { width } : undefined">
    <SelectRoot :model-value="selected" :disabled="disabled" @update:model-value="choose">
      <SelectTrigger
        v-bind="$attrs"
        class="y-select"
        :class="[`y-select-${variant}`, { clearable: clearable && current }]"
        :aria-label="ariaLabel"
      >
        <i v-if="current?.ramp" class="ramp y-menu-ramp" :class="current.ramp" />
        <SelectValue class="y-select-value" :placeholder="placeholder">{{
          current?.label
        }}</SelectValue>
        <SelectIcon class="y-select-chevron"><Icon name="chevron_down" :size="12" /></SelectIcon>
      </SelectTrigger>
      <SelectPortal :to="host">
        <SelectContent
          class="y-popover y-select-content"
          position="popper"
          :side-offset="4"
          align="start"
        >
          <SelectViewport class="y-select-viewport">
            <SelectGroup v-for="group in groups" :key="group.key" class="y-select-group">
              <SelectLabel v-if="group.label" class="y-select-group-label">{{ group.label }}</SelectLabel>
              <SelectItem
                v-for="option in group.options"
                :key="key(option.value)"
                :value="key(option.value)"
                :disabled="option.disabled"
                class="y-menu-item"
              >
                <Icon v-if="option.icon" :name="option.icon" :size="15" />
                <i v-if="option.ramp" class="ramp y-menu-ramp" :class="option.ramp" />
                <SelectItemText>{{ option.label }}</SelectItemText>
                <span v-if="option.badge" class="y-menu-badge">{{ option.badge }}</span>
                <span v-if="option.hint" class="y-menu-hint">{{ option.hint }}</span>
                <SelectItemIndicator class="y-menu-check">
                  <Icon name="checkmark" :size="14" />
                </SelectItemIndicator>
              </SelectItem>
            </SelectGroup>
            <div v-if="!options.length" class="y-menu-empty">—</div>
          </SelectViewport>
        </SelectContent>
      </SelectPortal>
    </SelectRoot>
    <button
      v-if="clearable && current && !disabled"
      type="button"
      class="y-select-clear"
      :aria-label="t('clear')"
      :title="t('clear')"
      @click="clear"
    >
      <Icon name="dismiss" :size="12" />
    </button>
  </span>
</template>
