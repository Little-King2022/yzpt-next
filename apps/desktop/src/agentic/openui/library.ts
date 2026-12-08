/**
 * Vue renderers for the shared OpenUI library (D-69). Names, prop order and schemas come from
 * ./schema.ts, the same module that generates the model prompt, so the two cannot drift.
 */
import {
  createLibrary,
  defineComponent as defineOpenUi,
  provideFormName,
  useFormName,
  useGetFieldValue,
  useIsStreaming,
  useOpenUI,
  useSetDefaultValue,
  useSetFieldValue,
  useTriggerAction,
  type ComponentRenderProps,
  type Library,
} from '@openuidev/vue-lang'
import { ElDialog } from 'element-plus'
import type { z } from 'zod'
import { computed, defineComponent, h, inject, onBeforeUnmount, onMounted, ref, watch, type Component, type Ref, type VNodeChild } from 'vue'
import AgentMarkdown from '../../agent/components/AgentMarkdown.vue'
import type { ClassicEntityTarget, ClassicTarget } from '../../app/classicNavigation'
import { t } from '../../app/i18n'
import BotDelegationCard from '../../bot/BotDelegationCard.vue'
import { useWorkbench } from '../../stores/workbench'
import AuthorizedImage from '../AuthorizedImage.vue'
import ClassicLink from '../ClassicLink.vue'
import ModelOpsTaskCard from '../../modelops/ModelOpsTaskCard.vue'
import ImageStudyResultCard from '../../modelops/ImageStudyResultCard.vue'
import ModelCandidateCard from '../../modelops/ModelCandidateCard.vue'
import { webUrl } from '../webSources'
import { useAgentic } from '../workspace'
import { actionPlan, mediaUrl, OPENUI_SCOPE_KEY, OPENUI_VIEW_KEY } from './actions'
import { ROOT, componentGroups, definitions, type ComponentName } from './schema'

type Props = Record<string, unknown>
type Render = (props: Props, renderNode: (value: unknown) => unknown) => VNodeChild

const str = (value: unknown) => (value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value))
const cell = (value: unknown) =>
  value == null ? '' : typeof value === 'number' ? value.toLocaleString('zh-CN', { maximumFractionDigits: 4 }) : String(value)
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])

function stateless(name: string, render: Render): Component<ComponentRenderProps<Props>> {
  return defineComponent({
    name: `OpenUi${name}`,
    props: { props: { type: Object, required: true }, renderNode: { type: Function, required: true } },
    setup: (input) => () => render(input.props as Props, input.renderNode as (value: unknown) => unknown),
  }) as unknown as Component<ComponentRenderProps<Props>>
}

const children = (props: Props, renderNode: (value: unknown) => unknown) =>
  list(props.children).map((child) => renderNode(child) as VNodeChild)

/** Local presentation state belongs to the surface, not to a recycled renderer instance. */
function surfaceValue<T extends number | boolean>(kind: string, initial: T) {
  const state = inject(OPENUI_VIEW_KEY, undefined)
  const host = ref<HTMLElement>()
  const value = ref<number | boolean>(initial) as Ref<T>
  let key = ''
  onMounted(() => {
    const path: number[] = []
    let node = host.value
    while (node?.parentElement && !node.classList.contains('openui-surface')) {
      path.unshift([...node.parentElement.children].indexOf(node))
      node = node.parentElement
    }
    key = `${kind}:${path.join('.')}`
    const saved = state?.value[key]
    if (typeof saved === typeof initial) value.value = saved as T
  })
  watch(value, next => { if (key && state) state.value[key] = next })
  onBeforeUnmount(() => { if (key && state) state.value[key] = value.value })
  return { host, value }
}

const Tabs = defineComponent({
  name: 'OpenUiTabs',
  props: { props: { type: Object, required: true }, renderNode: { type: Function, required: true } },
  setup(input) {
    const { host, value: active } = surfaceValue<number>('tabs', 0)
    return () => {
      const items = list((input.props as Props).items) as { props?: Props }[]
      const current = items[active.value]?.props
      return h('div', { ref: host, class: 'ou-tabs' }, [
        h('div', { class: 'ou-tablist', role: 'tablist' }, items.map((item, index) =>
          h('button', {
            type: 'button', role: 'tab', 'aria-selected': active.value === index,
            class: { active: active.value === index }, onClick: () => (active.value = index),
          }, str(item.props?.title)),
        )),
        current ? h('div', { class: 'ou-flex column', role: 'tabpanel' }, children(current, input.renderNode as (v: unknown) => unknown)) : null,
      ])
    }
  },
})

const Dialog = defineComponent({
  name: 'OpenUiDialog',
  props: { props: { type: Object, required: true }, renderNode: { type: Function, required: true } },
  setup(input) {
    const { host, value: open } = surfaceValue<boolean>('dialog', false)
    return () => {
      const props = input.props as Props
      return h('div', { ref: host, class: 'ou-dialog' }, [
        h('button', { type: 'button', class: 'ou-button', onClick: () => (open.value = true) }, str(props.label)),
        h(ElDialog, {
          modelValue: open.value, 'onUpdate:modelValue': (value: boolean) => (open.value = value),
          appendToBody: true, width: '520px', class: 'agent-dialog', title: str(props.title) || undefined,
        }, () => h('div', { class: 'ou-flex column' }, children(props, input.renderNode as (v: unknown) => unknown))),
      ])
    }
  },
})

const Button = defineComponent({
  name: 'OpenUiButton',
  props: { props: { type: Object, required: true }, renderNode: { type: Function, required: true } },
  setup(input) {
    const trigger = useTriggerAction()
    const formName = useFormName()
    const streaming = useIsStreaming()
    return () => {
      const props = input.props as Props
      const label = str(props.label)
      return h('button', {
        type: 'button', class: ['ou-button', str(props.variant) || 'default'], disabled: streaming.value,
        onClick: () => trigger(label, formName?.value, actionPlan(props.action)),
      }, label)
    }
  },
})

const Form = defineComponent({
  name: 'OpenUiForm',
  props: { props: { type: Object, required: true }, renderNode: { type: Function, required: true } },
  setup(input) {
    const name = computed(() => str((input.props as Props).name) || undefined)
    provideFormName(name)
    return () => {
      const props = input.props as Props
      const renderNode = input.renderNode as (value: unknown) => unknown
      return h('form', { class: 'ou-form', onSubmit: (event: Event) => event.preventDefault() }, [
        ...list(props.fields).map((field) => renderNode(field) as VNodeChild),
        renderNode(props.submit) as VNodeChild,
      ])
    }
  },
})

/** A form input bound to the renderer's form state, seeded once with the program's value. */
function field(type: string, render: (props: Props, value: unknown, set: (value: unknown, save?: boolean) => void, disabled: boolean) => VNodeChild) {
  return defineComponent({
    name: `OpenUi${type}`,
    props: { props: { type: Object, required: true }, renderNode: { type: Function, required: true } },
    setup(input) {
      const formName = useFormName()
      const getValue = useGetFieldValue()
      const setValue = useSetFieldValue()
      const streaming = useIsStreaming()
      // The renderer's store is not Vue-reactive; a store revision makes reads tracked.
      const revision = ref(0)
      onBeforeUnmount(useOpenUI().store.subscribe(() => revision.value++))
      const initial = (input.props as Props).value
      if (initial !== undefined && initial !== null)
        useSetDefaultValue({ formName: formName?.value, componentType: type, name: str((input.props as Props).name), defaultValue: initial })
      return () => {
        const props = input.props as Props
        const name = str(props.name)
        void revision.value
        const stored = getValue(formName?.value, name)
        const value = stored === undefined ? props.value : stored
        return render(props, value, (next, save = true) => setValue(formName?.value, type, name, next, save), streaming.value)
      }
    },
  })
}

const TextField = field('TextField', (props, value, set, disabled) => {
  const variant = str(props.variant)
  const common = {
    value: value == null ? '' : String(value), placeholder: str(props.placeholder) || undefined, disabled,
    required: props.required === true, name: str(props.name),
  }
  return h('label', { class: 'ou-field' }, [
    h('span', str(props.label)),
    variant === 'long'
      ? h('textarea', { ...common, rows: 3,
          onInput: (event: Event) => set((event.target as HTMLTextAreaElement).value, false),
          onBlur: (event: Event) => set((event.target as HTMLTextAreaElement).value) })
      : h('input', { ...common, type: variant === 'number' ? 'number' : 'text',
          onInput: (event: Event) => {
            const raw = (event.target as HTMLInputElement).value
            set(variant === 'number' && raw !== '' ? Number(raw) : raw, false)
          },
          onBlur: () => set(value) }),
  ])
})
const Checkbox = field('Checkbox', (props, value, set, disabled) =>
  h('label', { class: 'ou-check' }, [
    h('input', { type: 'checkbox', checked: value === true, disabled,
      onChange: (event: Event) => set((event.target as HTMLInputElement).checked) }),
    h('span', str(props.label)),
  ]),
)
const Choice = field('Choice', (props, value, set, disabled) => {
  const multiple = props.multiple === true
  const selected = Array.isArray(value) ? value.map(String) : value == null ? [] : [String(value)]
  const options = list(props.options) as { props?: Props }[]
  return h('fieldset', { class: 'ou-choices', disabled }, [
    h('legend', str(props.label)),
    ...options.map((option) => {
      const key = str(option.props?.value)
      return h('button', {
        type: 'button', class: 'ou-chip', 'aria-pressed': selected.includes(key),
        onClick: () => set(multiple ? (selected.includes(key) ? selected.filter((item) => item !== key) : [...selected, key]) : key),
      }, str(option.props?.label))
    }),
  ])
})
const Slider = field('Slider', (props, value, set, disabled) => {
  const min = Number(props.min ?? 0)
  const max = Number(props.max ?? 100)
  return h('label', { class: 'ou-field' }, [
    h('span', [str(props.label), ' ', h('output', cell(value ?? min))]),
    h('input', { type: 'range', min, max, step: props.step ?? 'any', value: Number(value ?? min), disabled,
      onInput: (event: Event) => set(Number((event.target as HTMLInputElement).value), false),
      onChange: (event: Event) => set(Number((event.target as HTMLInputElement).value)) }),
  ])
})
const DateInput = field('DateInput', (props, value, set, disabled) => {
  const variant = str(props.variant)
  return h('label', { class: 'ou-field' }, [
    h('span', str(props.label)),
    h('input', { type: variant === 'time' ? 'time' : variant === 'datetime' ? 'datetime-local' : 'date',
      value: value == null ? '' : String(value), disabled,
      onChange: (event: Event) => set((event.target as HTMLInputElement).value) }),
  ])
})

function openSource(event: MouseEvent) {
  const href = (event.currentTarget as HTMLAnchorElement).href
  void useWorkbench().perform(() => window.yzpt.shell.openExternal(href))
}

const renderers: Record<ComponentName, Component<ComponentRenderProps<Props>>> = {
  Stack: stateless('Stack', (props, renderNode) =>
    h('div', { class: ['ou-flex', str(props.direction) || 'column', `align-${str(props.align) || 'stretch'}`] }, children(props, renderNode))),
  Card: stateless('Card', (props, renderNode) =>
    h('section', { class: 'ou-card' }, [
      props.title ? h('h4', { class: 'ou-card-title' }, str(props.title)) : null,
      h('div', { class: 'ou-flex column' }, children(props, renderNode)),
    ])),
  Text: stateless('Text', (props) =>
    h(AgentMarkdown, { class: ['ou-text', str(props.variant) || 'body'], text: str(props.text), copyable: false })),
  Badge: stateless('Badge', (props) => h('span', { class: ['ou-badge', str(props.tone) || 'neutral'] }, str(props.text))),
  Metric: stateless('Metric', (props) =>
    h('div', { class: ['ou-metric', str(props.tone)] }, [
      h('span', { class: 'ou-metric-value' }, [cell(props.value), props.unit ? h('small', str(props.unit)) : null]),
      h('span', { class: 'ou-metric-label' }, str(props.label)),
    ])),
  Table: stateless('Table', (props) => {
    const columns = (list(props.columns) as { props?: Props }[]).slice(0, 24).map((column) => column.props ?? {})
    const rows = list(props.rows).slice(0, 500).map(list)
    return h('div', { class: 'ou-table' }, h('table', [
      props.caption ? h('caption', str(props.caption)) : null,
      h('thead', h('tr', columns.map((column) =>
        h('th', [str(column.label), column.unit ? h('small', ` ${str(column.unit)}`) : null])))),
      h('tbody', rows.map((row) => h('tr', columns.map((column, index) => {
        const value = row[index]
        const link = column.format === 'link' ? webUrl(value) : undefined
        return h('td', link ? h('a', { href: link.href, onClick: (event: MouseEvent) => { event.preventDefault(); openSource(event) } }, t('webOpenSource')) : cell(value))
      })))),
    ]))
  }),
  Col: stateless('Col', () => null),
  BarChart: stateless('BarChart', (props) => {
    const labels = list(props.labels).slice(0, 60).map(str)
    const values = list(props.values).slice(0, labels.length).map(Number)
    const max = Number(props.max) || Math.max(0, ...values.map((value) => (Number.isFinite(value) ? value : 0)))
    return h('figure', { class: 'ou-bars', role: 'img', 'aria-label': str(props.caption) || undefined }, [
      props.caption ? h('figcaption', str(props.caption)) : null,
      ...labels.map((label, index) => {
        const value = values[index]
        const ratio = max > 0 && Number.isFinite(value) ? Math.max(0, Math.min(1, value / max)) : 0
        return h('div', { class: 'ou-bar' }, [
          h('span', { class: 'ou-bar-label', title: label }, label),
          h('span', { class: 'ou-bar-track' }, h('span', { class: 'ou-bar-fill', style: { width: `${ratio * 100}%` } })),
          h('span', { class: 'ou-bar-value' }, [cell(value), props.unit ? h('small', ` ${str(props.unit)}`) : null]),
        ])
      }),
    ])
  }),
  Tabs: Tabs as unknown as Component<ComponentRenderProps<Props>>,
  Tab: stateless('Tab', (props, renderNode) => h('div', { class: 'ou-flex column' }, children(props, renderNode))),
  Dialog: Dialog as unknown as Component<ComponentRenderProps<Props>>,
  Divider: stateless('Divider', () => h('hr', { class: 'ou-divider' })),
  Button: Button as unknown as Component<ComponentRenderProps<Props>>,
  Form: Form as unknown as Component<ComponentRenderProps<Props>>,
  TextField: TextField as unknown as Component<ComponentRenderProps<Props>>,
  Checkbox: Checkbox as unknown as Component<ComponentRenderProps<Props>>,
  Choice: Choice as unknown as Component<ComponentRenderProps<Props>>,
  Option: stateless('Option', () => null),
  Slider: Slider as unknown as Component<ComponentRenderProps<Props>>,
  DateInput: DateInput as unknown as Component<ComponentRenderProps<Props>>,
  Image: defineComponent({
    name: 'OpenUiImage',
    props: { props: { type: Object, required: true }, renderNode: { type: Function, required: true } },
    setup(input) {
      const surfaceScope = inject(OPENUI_SCOPE_KEY, undefined)
      return () => {
        const props = input.props as Props
        const src = mediaUrl(props.src)
        return src
          ? h('figure', { class: 'ou-image' }, h(AuthorizedImage, { src, alt: str(props.description), scope: surfaceScope?.value }))
          : null
      }
    },
  }) as unknown as Component<ComponentRenderProps<Props>>,
  EntityLink: stateless('EntityLink', (props) =>
    str(props.entityType) === 'cv_image_study'
      ? h(ImageStudyResultCard, { studyId: str(props.entityId), label: str(props.label) })
      : h('button', {
      type: 'button', class: 'ou-entity',
      onClick: () => useAgentic().openEntity(str(props.entityType), str(props.entityId), str(props.workspaceId) || undefined),
    }, str(props.label))),
  ClassicLink: stateless('ClassicLink', (props) =>
    h(ClassicLink, {
      target: {
        page: str(props.page), workspaceId: str(props.workspaceId), experimentId: str(props.experimentId),
        observationId: str(props.observationId), datasetId: str(props.datasetId),
      } as ClassicTarget,
      label: str(props.label),
    })),
  ClassicResultLink: stateless('ClassicResultLink', (props) =>
    h(ClassicLink, {
      target: { entityType: str(props.entityType), entityId: str(props.entityId), workspaceId: str(props.workspaceId) } as ClassicEntityTarget,
      label: str(props.label),
    })),
  ModelOpsTask: stateless('ModelOpsTask', (props) =>
    h(ModelOpsTaskCard, { taskId: str(props.taskId), label: str(props.label) })),
  ModelCandidate: stateless('ModelCandidate', (props) => h(ModelCandidateCard, {
    name: str(props.name), family: str(props.family), status: str(props.status),
    metricLabel: str(props.metricLabel), metricValue: str(props.metricValue), taskId: str(props.taskId),
  })),
  BotDelegations: stateless('BotDelegations', (props) =>
    h(BotDelegationCard, {
      delegationIds: list(props.delegationIds).map(str).filter(Boolean),
      title: str(props.title) || undefined,
    }),
  ),
}

export const library: Library = createLibrary({
  root: ROOT,
  componentGroups,
  components: (Object.keys(definitions) as ComponentName[]).map((name) =>
    defineOpenUi({
      name,
      description: definitions[name].description,
      props: definitions[name].props as z.ZodObject,
      component: renderers[name],
    }),
  ),
})

/** Components whose surfaces render as bare navigation buttons or custom cards, without an extra outer card frame. */
export const NAVIGATION_COMPONENTS = new Set(['ClassicLink', 'ClassicResultLink', 'BotDelegations'])
