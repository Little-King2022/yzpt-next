/**
 * The single OpenUI component library contract (D-69). Framework-free: the Vue renderer binds
 * these schemas to components, and resources/tools/generate_openui.mjs builds the same library
 * with @openuidev/lang-core to produce the model prompt and the spec the Python backend reads.
 *
 * Stored programs carry no prop names, so position is the meaning: add props only at the end,
 * never reorder or remove one, and regenerate resources/openui/library.json after any change.
 */
import { createLibrary, defineComponent, generateSystemPrompt, tagSchemaId } from '@openuidev/lang-core'
import { z } from 'zod'

export const ROOT = 'Stack'

/** Button behaviour: an Action([...]) or a single @ToAssistant / @OpenUrl step. */
const ActionExpression = z.any()
tagSchemaId(ActionExpression, 'ActionExpression')

const tone = z.enum(['neutral', 'success', 'warning', 'danger'])
export const ENTITY_TYPES = [
  'experiment', 'observation', 'dataset', 'field', 'plot', 'artifact', 'attachment', 'job',
  'project', 'analysis', 'measurement', 'measurement_job', 'report', 'recipe', 'pointcloud_result',
  'raster_regression', 'selection_set', 'plot_comparison', 'measurement_batch',
  'phenotype_result_set', 'trial_plot', 'material', 'cv_task', 'cv_image_study',
] as const
export const CLASSIC_PAGES = ['overview', 'map', 'attributes', 'tasks', 'catalog', 'table', 'phenotyping'] as const
export const CLASSIC_RESULT_TYPES = [
  'job', 'measurement', 'measurement_job', 'phenotype_result_set', 'measurement_batch', 'analysis',
  'report', 'selection_set', 'plot_comparison', 'pointcloud_result', 'raster_regression', 'recipe',
] as const

// Recursive slots resolve lazily through getters; the union is defined after every member.
let Node: z.ZodType
let Field: z.ZodType
const nodes = (): z.ZodArray<z.ZodType> => z.array(Node)

const Stack = z.object({
  get children() { return nodes() },
  direction: z.enum(['column', 'row']).optional(),
  align: z.enum(['start', 'center', 'end', 'stretch']).optional(),
})
const Card = z.object({ get children() { return nodes() }, title: z.string().optional() })
const Text = z.object({ text: z.string(), variant: z.enum(['body', 'caption', 'title', 'heading']).optional() })
const Badge = z.object({ text: z.string(), tone: tone.optional() })
const Metric = z.object({
  label: z.string(), value: z.union([z.string(), z.number()]), unit: z.string().optional(), tone: tone.optional(),
})
const Col = z.object({ label: z.string(), unit: z.string().optional(), format: z.enum(['text', 'link']).optional() })
const Table = z.object({
  columns: z.array(Col),
  rows: z.array(z.array(z.union([z.string(), z.number(), z.boolean(), z.null()]))),
  caption: z.string().optional(),
})
const BarChart = z.object({
  labels: z.array(z.string()), values: z.array(z.number()), unit: z.string().optional(),
  caption: z.string().optional(), max: z.number().optional(),
})
const Tab = z.object({ title: z.string(), get children() { return nodes() } })
const Tabs = z.object({ items: z.array(Tab) })
const Dialog = z.object({ label: z.string(), get children() { return nodes() }, title: z.string().optional() })
const Divider = z.object({})
const Button = z.object({
  label: z.string(), action: ActionExpression.optional(),
  variant: z.enum(['default', 'primary', 'borderless']).optional(),
})
const Form = z.object({ name: z.string(), get fields(): z.ZodArray<z.ZodType> { return z.array(Field) }, submit: Button })
const TextField = z.object({
  name: z.string(), label: z.string(), placeholder: z.string().optional(),
  variant: z.enum(['text', 'long', 'number']).optional(), required: z.boolean().optional(),
  value: z.union([z.string(), z.number()]).optional(),
})
const Checkbox = z.object({ name: z.string(), label: z.string(), value: z.boolean().optional() })
const Option = z.object({ value: z.string(), label: z.string() })
const Choice = z.object({
  name: z.string(), label: z.string(), options: z.array(Option), multiple: z.boolean().optional(),
  value: z.union([z.string(), z.array(z.string())]).optional(),
})
const Slider = z.object({
  name: z.string(), label: z.string(), min: z.number(), max: z.number(), step: z.number().optional(),
  value: z.number().optional(),
})
const DateInput = z.object({
  name: z.string(), label: z.string(), variant: z.enum(['date', 'time', 'datetime']).optional(),
  value: z.string().optional(),
})
const Image = z.object({ src: z.string(), description: z.string() })
const EntityLink = z.object({
  entityType: z.enum(ENTITY_TYPES), entityId: z.string(), label: z.string(), workspaceId: z.string().optional(),
})
const ClassicLink = z.object({
  page: z.enum(CLASSIC_PAGES), workspaceId: z.string(), label: z.string(), experimentId: z.string().optional(),
  observationId: z.string().optional(), datasetId: z.string().optional(),
})
const ClassicResultLink = z.object({
  entityType: z.enum(CLASSIC_RESULT_TYPES), entityId: z.string(), workspaceId: z.string(), label: z.string(),
})
const ModelOpsTask = z.object({ taskId: z.string(), label: z.string() })
const ModelCandidate = z.object({
  name: z.string(), family: z.string(), status: z.string(), metricLabel: z.string().optional(),
  metricValue: z.string().optional(), taskId: z.string().optional(),
})
const BotDelegations = z.object({
  delegationIds: z.array(z.string()),
  title: z.string().optional(),
})

Field = z.union([TextField, Checkbox, Choice, Slider, DateInput])
Node = z.union([
  Stack, Card, Text, Badge, Metric, Table, BarChart, Tabs, Dialog, Divider, Button, Form,
  TextField, Checkbox, Choice, Slider, DateInput, Image, EntityLink, ClassicLink, ClassicResultLink,
  ModelOpsTask,
  ModelCandidate,
  BotDelegations,
])

/** Name → description and props, in prompt order. Descriptions state units, ranges and choices. */
export const definitions = {
  Stack: { props: Stack, description: 'Vertical (default) or horizontal group. The root of every program.' },
  Card: { props: Card, description: 'Bordered group with an optional heading.' },
  Text: {
    props: Text,
    description: 'Markdown text. variant: body (default), caption = secondary note, title, heading = section heading.',
  },
  Badge: { props: Badge, description: 'Short status label.' },
  Metric: { props: Metric, description: 'One key figure. value is a number or preformatted text; unit e.g. "cm", "%".' },
  Table: {
    props: Table,
    description: 'Comparison or result table. Each row lists one cell per column in column order; null = unknown.',
  },
  Col: { props: Col, description: 'Table column. format "link" renders an http(s) cell as a source link.' },
  BarChart: {
    props: BarChart,
    description: 'Horizontal bars for real numeric values; labels and values have equal length. max fixes the scale.',
  },
  Tabs: { props: Tabs, description: 'Tabbed groups.' },
  Tab: { props: Tab, description: 'One tab of Tabs.' },
  Dialog: { props: Dialog, description: 'Button labelled label that opens children in a dialog.' },
  Divider: { props: Divider, description: 'Horizontal rule.' },
  Button: {
    props: Button,
    description:
      'Without action, a click sends label to you as the user\'s next message. Use @ToAssistant("message") for a different message.',
  },
  Form: {
    props: Form,
    description: 'Input group. Clicking submit sends its message together with every field value keyed by field name.',
  },
  TextField: { props: TextField, description: 'Text input; variant long = multi-line, number = numeric.' },
  Checkbox: { props: Checkbox, description: 'Boolean input.' },
  Choice: { props: Choice, description: 'Single choice, or several when multiple is true.' },
  Option: { props: Option, description: 'One Choice option.' },
  Slider: { props: Slider, description: 'Numeric range input.' },
  DateInput: { props: DateInput, description: 'Date and/or time input; value in ISO 8601.' },
  Image: {
    props: Image,
    description: 'Image from "attachment:<id>", "artifact:<id>" or a data:image/(png|jpeg|webp|gif);base64 URI only.',
  },
  EntityLink: {
    props: EntityLink,
    description: 'Opens a saved record in the side panel. entityType "project" takes the project path as entityId.',
  },
  ClassicLink: {
    props: ClassicLink,
    description: 'Local button to a Classic page. Prefer show_classic_page(s) over writing this by hand.',
  },
  ClassicResultLink: {
    props: ClassicResultLink,
    description: 'Local button to a saved result in Classic. Prefer show_classic_results over writing this by hand.',
  },
  ModelOpsTask: {
    props: ModelOpsTask,
    description: 'Model-workshop modelling task card with live stage states and an open button; taskId from hand_over_modelling_task.',
  },
  ModelCandidate: {
    props: ModelCandidate,
    description: 'Registered or evaluated CV model candidate. Use only tool-returned status and metrics; taskId opens its workshop task.',
  },
  BotDelegations: {
    props: BotDelegations,
    description: 'Live sub-agent delegation status card with click-to-open conversation links; published automatically by delegate_project_task / delegate_cv_task.',
  },
} as const

export type ComponentName = keyof typeof definitions

export const componentGroups = [
  { name: 'Layout', components: ['Stack', 'Card', 'Tabs', 'Tab', 'Dialog', 'Divider'] },
  { name: 'Content', components: ['Text', 'Badge', 'Metric', 'Table', 'Col', 'BarChart', 'Image'] },
  {
    name: 'Input',
    components: ['Button', 'Form', 'TextField', 'Checkbox', 'Choice', 'Option', 'Slider', 'DateInput'],
    notes: ['Field values travel with every click inside the same Form. Use fields only when you need an answer.'],
  },
  {
    name: 'Navigation',
    components: ['EntityLink', 'ClassicLink', 'ClassicResultLink', 'ModelOpsTask', 'ModelCandidate', 'BotDelegations'],
  },
]

export const promptOptions = {
  preamble:
    'render_ui publishes an interactive surface in the user\'s conversation. Its `program` argument is ' +
    'openui-lang, a declarative UI language: write only openui-lang there, no markdown fences and no prose.',
  additionalRules: [
    'Write every visible label and text in the user\'s language (Simplified Chinese by default).',
    'Use only values from tool results or the conversation. Never invent rows, numbers, IDs or links to fill the UI.',
    'Keep internal IDs in navigation component arguments only; labels show names, dates, traits and units.',
    'Query, Mutation, $variables and @-functions other than the Action steps are unavailable.',
    '@OpenUrl accepts public http(s) URLs only.',
    'To revise a surface, call render_ui again with the same surface_id and the complete new program.',
  ],
  examples: [
    [
      'root = Stack([title, kpis, table, next])',
      'title = Text("株高结果", "heading")',
      'kpis = Stack([m1, m2], "row")',
      'm1 = Metric("小区数", 120)',
      'm2 = Metric("平均株高", 78.4, "cm")',
      'table = Table([Col("小区"), Col("株高", "cm")], [["P001", 80.2], ["P002", 76.6]])',
      'next = Button("导出明细", @ToAssistant("导出株高明细表"), "primary")',
    ].join('\n'),
    [
      'root = Stack([head, scope, tabs, pick, more])',
      'head = Text("三个品种如何选择", "heading")',
      'scope = Text("依据本次观测的株高与覆盖度", "caption")',
      'tabs = Tabs([compare, choose])',
      'compare = Tab("对比", [table, bars])',
      'table = Table([Col("品种"), Col("株高", "cm"), Col("覆盖度", "%")], [["甲", 82.1, 64], ["乙", 75.4, 71], ["丙", 79.9, 58]])',
      'bars = BarChart(["甲", "乙", "丙"], [64, 71, 58], "%", "覆盖度")',
      'choose = Tab("如何选择", [advice])',
      'advice = Card([Text("- **看重覆盖度**：乙\\n- **看重株高**：甲")], "建议")',
      'pick = Form("preference", [goal], submit)',
      'goal = Choice("goal", "更看重", [Option("cover", "覆盖度"), Option("height", "株高")])',
      'submit = Button("按我的偏好推荐", null, "primary")',
      'more = Stack([ask1, ask2], "row")',
      'ask1 = Button("查看小区明细", @ToAssistant("列出三个品种的小区明细"), "borderless")',
      'ask2 = Button("比较往期观测", @ToAssistant("比较三个品种在往期观测中的表现"), "borderless")',
    ].join('\n'),
  ],
}

/** The serialized library and the render_ui prompt, built exactly as the renderer sees the library. */
export function buildSpec() {
  const library = createLibrary({
    root: ROOT,
    componentGroups,
    components: Object.entries(definitions).map(([name, item]) =>
      defineComponent({ name, description: item.description, props: item.props, component: null }),
    ),
  })
  const spec = library.toSpec()
  return { root: ROOT, spec, prompt: generateSystemPrompt({ library: spec, promptOptions }) }
}
