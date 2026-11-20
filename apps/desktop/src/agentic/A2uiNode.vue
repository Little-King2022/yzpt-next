<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  CATALOG,
  boundPath,
  getPointer,
  mediaUrl,
  resolvePointer,
  resolveValue,
  type Json,
  type Scope,
} from './a2ui'
import AuthorizedImage from './AuthorizedImage.vue'
import ClassicLink from './ClassicLink.vue'
import AgentMarkdown from '../agent/components/AgentMarkdown.vue'
import { t } from '../app/i18n'
import { useWorkbench } from '../stores/workbench'
import { webUrl } from './webSources'

defineOptions({ name: 'A2uiNode' })
const props = defineProps<{
  id: string
  components: Record<string, Record<string, unknown>>
  scope: Scope
  disabled: boolean
}>()
const emit = defineEmits<{
  (e: 'update', path: string, value: Json): void
  (e: 'action', name: string, source: string, context: Record<string, Json>): void
  (e: 'entity', type: string, id: string, workspaceId?: string): void
}>()
const node = computed(() => props.components[props.id])
const kind = computed(() => (node.value && CATALOG.has(String(node.value.component)) ? String(node.value.component) : ''))
const v = (key: string) => resolveValue(node.value?.[key], props.scope)
const text = (key: string) => {
  const value = v(key)
  return value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value)
}
const tab = ref(0)
const modalOpen = ref(false)

/** Static children or a template over a data-model list. */
const children = computed<{ id: string; scope: Scope }[]>(() => {
  const value = node.value?.children
  if (Array.isArray(value)) return value.map((id) => ({ id: String(id), scope: props.scope }))
  if (value && typeof value === 'object') {
    const template = value as { path: string; componentId: string }
    const base = resolvePointer(props.scope, template.path)
    const list = getPointer(props.scope.model, base)
    if (!Array.isArray(list)) return []
    return list.slice(0, 200).map((_, index) => ({
      id: template.componentId,
      scope: { model: props.scope.model, base: `${base}/${index}`, index },
    }))
  }
  return []
})
function update(key: string, value: Json) {
  const path = boundPath(node.value?.[key], props.scope)
  if (path) emit('update', path, value)
}
function act() {
  const event = (node.value?.action as { event?: { name: string; context?: Json } })?.event
  if (!event) return
  const context = resolveValue(event.context || {}, props.scope) as Record<string, Json>
  emit('action', event.name, props.id, context)
}
const choices = computed(() => {
  const options = v('options')
  return Array.isArray(options)
    ? options.map((item) =>
        item && typeof item === 'object'
          ? { label: String((item as Record<string, Json>).label ?? ''), value: String((item as Record<string, Json>).value ?? '') }
          : { label: String(item), value: String(item) },
      )
    : []
})
const selectedChoices = computed(() => {
  const value = v('value')
  return Array.isArray(value) ? value.map(String) : value == null ? [] : [String(value)]
})
function toggleChoice(value: string) {
  const multiple = node.value?.variant === 'multipleSelection'
  const current = selectedChoices.value
  update('value', multiple ? (current.includes(value) ? current.filter((item) => item !== value) : [...current, value]) : [value])
}
const columns = computed(() => {
  const value = v('columns')
  return Array.isArray(value) ? (value as Record<string, Json>[]).slice(0, 24) : []
})
const rows = computed(() => {
  const value = v('rows')
  return Array.isArray(value) ? (value as Record<string, Json>[]).slice(0, 500) : []
})
/** Bars scale to `max` when given, else to the largest value; negative values clamp to zero. */
const bars = computed(() => {
  const data = v('data')
  if (!Array.isArray(data)) return []
  const labelKey = String(node.value?.labelKey || 'label'),
    valueKey = String(node.value?.valueKey || 'value')
  const items = (data as Record<string, Json>[]).slice(0, 60).map((item) => ({
    label: String(item?.[labelKey] ?? ''),
    value: Number(item?.[valueKey]),
  }))
  const max = Number(v('max')) || Math.max(0, ...items.map((item) => (Number.isFinite(item.value) ? item.value : 0)))
  return items.map((item) => ({
    ...item,
    ratio: max > 0 && Number.isFinite(item.value) ? Math.max(0, Math.min(1, item.value / max)) : 0,
  }))
})
const image = computed(() => mediaUrl(v('url'), (path) => path))
const workbench = useWorkbench()
function openSource(event: MouseEvent) {
  const href = (event.currentTarget as HTMLAnchorElement).href
  void workbench.perform(() => window.yzpt.shell.openExternal(href))
}
const cell = (value: Json) =>
  value == null ? '' : typeof value === 'number' ? value.toLocaleString('zh-CN', { maximumFractionDigits: 4 }) : String(value)
</script>
<template>
  <template v-if="node && kind">
    <AgentMarkdown v-if="kind === 'Text'" class="a2-text" :class="String(node.variant || 'body')" :text="text('text')" :copyable="false" />
    <span v-else-if="kind === 'Badge'" class="a2-badge" :class="String(node.tone || 'neutral')">{{ text('text') }}</span>
    <div v-else-if="kind === 'Metric'" class="a2-metric" :class="String(node.tone || '')">
      <span class="a2-metric-value">{{ text('value') }}<small v-if="node.unit">{{ text('unit') }}</small></span>
      <span class="a2-metric-label">{{ text('label') }}</span>
    </div>
    <div v-else-if="kind === 'Row' || kind === 'Column' || kind === 'List'" class="a2-flex" :class="[kind.toLowerCase(), String(node.direction || ''), `justify-${node.justify || 'start'}`, `align-${node.align || 'stretch'}`]">
      <A2uiNode v-for="(child, index) in children" :key="child.id + index" v-bind="{ id: child.id, components, scope: child.scope, disabled }" @update="(p, x) => emit('update', p, x)" @action="(n, s, c) => emit('action', n, s, c)" @entity="(t, i, w) => emit('entity', t, i, w)" />
    </div>
    <section v-else-if="kind === 'Card'" class="a2-card">
      <A2uiNode v-bind="{ id: String(node.child), components, scope, disabled }" @update="(p, x) => emit('update', p, x)" @action="(n, s, c) => emit('action', n, s, c)" @entity="(t, i, w) => emit('entity', t, i, w)" />
    </section>
    <div v-else-if="kind === 'Tabs'" class="a2-tabs">
      <div class="a2-tablist" role="tablist">
        <button v-for="(item, index) in (node.tabs as { title: Json; child: string }[])" :key="index" role="tab" :aria-selected="tab === index" :class="{ active: tab === index }" @click="tab = index">{{ resolveValue(item.title, scope) }}</button>
      </div>
      <A2uiNode v-if="(node.tabs as { child: string }[])[tab]" v-bind="{ id: (node.tabs as { child: string }[])[tab].child, components, scope, disabled }" @update="(p, x) => emit('update', p, x)" @action="(n, s, c) => emit('action', n, s, c)" @entity="(t, i, w) => emit('entity', t, i, w)" />
    </div>
    <div v-else-if="kind === 'Modal'" class="a2-modal">
      <div role="button" tabindex="0" @click="modalOpen = true" @keydown.enter="modalOpen = true">
        <A2uiNode v-bind="{ id: String(node.trigger), components, scope, disabled }" @update="(p, x) => emit('update', p, x)" @action="(n, s, c) => emit('action', n, s, c)" @entity="(t, i, w) => emit('entity', t, i, w)" />
      </div>
      <el-dialog v-model="modalOpen" append-to-body width="520px" class="agent-dialog">
        <A2uiNode v-bind="{ id: String(node.content), components, scope, disabled }" @update="(p, x) => emit('update', p, x)" @action="(n, s, c) => emit('action', n, s, c)" @entity="(t, i, w) => emit('entity', t, i, w)" />
      </el-dialog>
    </div>
    <hr v-else-if="kind === 'Divider'" class="a2-divider" :class="String(node.axis || 'horizontal')" />
    <button v-else-if="kind === 'Button'" type="button" class="a2-button" :class="String(node.variant || 'default')" :disabled="disabled" @click="act">
      <A2uiNode v-if="node.child" v-bind="{ id: String(node.child), components, scope, disabled }" />
      <span v-else>{{ text('text') }}</span>
    </button>
    <label v-else-if="kind === 'TextField'" class="a2-field">
      <span>{{ text('label') }}</span>
      <textarea v-if="node.variant === 'longText'" :value="text('value')" :placeholder="text('placeholder')" :disabled="disabled" rows="3" @input="update('value', ($event.target as HTMLTextAreaElement).value)" />
      <input v-else :type="node.variant === 'number' ? 'number' : node.variant === 'obscured' ? 'password' : 'text'" :value="text('value')" :placeholder="text('placeholder')" :disabled="disabled" @input="update('value', node.variant === 'number' ? Number(($event.target as HTMLInputElement).value) : ($event.target as HTMLInputElement).value)" />
    </label>
    <label v-else-if="kind === 'CheckBox'" class="a2-check">
      <input type="checkbox" :checked="!!v('value')" :disabled="disabled" @change="update('value', ($event.target as HTMLInputElement).checked)" /><span>{{ text('label') }}</span>
    </label>
    <fieldset v-else-if="kind === 'ChoicePicker'" class="a2-choices" :disabled="disabled">
      <legend>{{ text('label') }}</legend>
      <button v-for="choice in choices" :key="choice.value" type="button" class="a2-chip" :aria-pressed="selectedChoices.includes(choice.value)" @click="toggleChoice(choice.value)">{{ choice.label }}</button>
    </fieldset>
    <label v-else-if="kind === 'Slider'" class="a2-field">
      <span>{{ text('label') }} <output>{{ text('value') }}</output></span>
      <input type="range" :min="Number(v('min') ?? 0)" :max="Number(v('max'))" :step="node.steps ? (Number(v('max')) - Number(v('min') ?? 0)) / Number(node.steps) : 'any'" :value="Number(v('value') ?? 0)" :disabled="disabled" @input="update('value', Number(($event.target as HTMLInputElement).value))" />
    </label>
    <label v-else-if="kind === 'DateTimeInput'" class="a2-field">
      <span>{{ text('label') }}</span>
      <input :type="node.enableTime && !node.enableDate ? 'time' : node.enableTime ? 'datetime-local' : 'date'" :value="text('value')" :disabled="disabled" @change="update('value', ($event.target as HTMLInputElement).value)" />
    </label>
    <figure v-else-if="kind === 'Image' && image" class="a2-image">
      <AuthorizedImage :src="image" :alt="text('description')" />
    </figure>
    <ClassicLink
      v-else-if="kind === 'ClassicLink'"
      :target="{
        page: text('page'),
        workspaceId: text('workspaceId'),
        experimentId: text('experimentId'),
        observationId: text('observationId'),
        datasetId: text('datasetId'),
      }"
      :label="text('label')"
      :disabled="disabled"
    />
    <ClassicLink
      v-else-if="kind === 'ClassicResultLink'"
      :target="{ entityType: text('entityType'), entityId: text('entityId'), workspaceId: text('workspaceId') }"
      :label="text('label')"
      :disabled="disabled"
    />
    <button v-else-if="kind === 'EntityLink'" type="button" class="a2-entity" @click="emit('entity', String(node.entityType), text('entityId'), text('workspaceId') || undefined)">{{ text('label') }}</button>
    <figure v-else-if="kind === 'BarChart'" class="a2-bars" role="img" :aria-label="text('caption') || undefined">
      <figcaption v-if="node.caption">{{ text('caption') }}</figcaption>
      <div v-for="(bar, index) in bars" :key="index" class="a2-bar">
        <span class="a2-bar-label" :title="bar.label">{{ bar.label }}</span>
        <span class="a2-bar-track"><span class="a2-bar-fill" :style="{ width: `${bar.ratio * 100}%` }" /></span>
        <span class="a2-bar-value">{{ cell(bar.value) }}<small v-if="node.unit"> {{ text('unit') }}</small></span>
      </div>
    </figure>
    <div v-else-if="kind === 'DataTable'" class="a2-table">
      <table>
        <caption v-if="node.caption">{{ text('caption') }}</caption>
        <thead><tr><th v-for="column in columns" :key="String(column.key)">{{ column.label }}<small v-if="column.unit"> {{ column.unit }}</small></th></tr></thead>
        <tbody><tr v-for="(row, index) in rows" :key="index"><td v-for="column in columns" :key="String(column.key)"><a v-if="column.format === 'link' && webUrl(row[String(column.key)])"
          :href="webUrl(row[String(column.key)])?.href" @click.prevent="openSource">{{ t('webOpenSource') }}</a>
          <template v-else>{{ cell(row[String(column.key)]) }}</template></td></tr></tbody>
      </table>
    </div>
  </template>
</template>
