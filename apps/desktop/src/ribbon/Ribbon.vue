<script setup lang="ts">
import { formatShortcut, matchesShortcut } from '../app/shortcuts'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ribbon, groupLevels, columns, type Item } from './manifest'
import { useCommands } from '../app/commands'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import Backstage from './Backstage.vue'

const commands = useCommands(),
  store = useWorkbench()
const active = ref('home'),
  standardCollapsed = ref(false),
  taskCollapsed = ref(true),
  flyout = ref(false),
  backstage = ref(false),
  root = ref<HTMLElement>(),
  width = ref(1400)
const taskDocument = computed(() => ['phenotyping', 'modelops', 'tasks'].includes(store.activeDocument))
const collapsed = computed({
  get: () => taskDocument.value ? taskCollapsed.value : standardCollapsed.value,
  set: (value: boolean) => {
    if (taskDocument.value) taskCollapsed.value = value
    else standardCollapsed.value = value
  },
})
watch(() => store.activeDocument, () => {
  flyout.value = false
  closeMenus()
})
const rasterActive = computed(() => store.activeDataset?.data.kind === 'raster')
const tabs = computed(() => ribbon.filter((tab) => !tab.contextual || rasterActive.value))
const tab = computed(() => tabs.value.find((item) => item.id === active.value) || tabs.value[0])
const levels = computed(() => groupLevels(tab.value.groups, width.value - 24))
watch(rasterActive, (value) => {
  if (!value && active.value === 'image') active.value = 'home'
})
watch(
  () => store.observationId,
  (id, previous) => {
    if (id && !previous && active.value === 'home' && !store.collection.features.length)
      active.value = 'plot'
  },
)
let observer: ResizeObserver
function command(item: Item) {
  return commands.byId[item.cmd]
}
function tooltip(item: Item) {
  const definition = command(item)
  return [t(definition.title), formatShortcut(definition.shortcut)].filter(Boolean).join('  ')
}
/** Dropdowns are fixed-positioned so the clipped ribbon body never hides them. */
function place(event: Event) {
  const details = event.currentTarget as HTMLDetailsElement
  if (!details.open) return
  root.value?.querySelectorAll('details[open]').forEach((element) => {
    if (element !== details) element.removeAttribute('open')
  })
  const menu = details.querySelector<HTMLElement>('.ribbon-dropdown')
  if (!menu) return
  const anchor = (details.closest('.command-cell') || details).getBoundingClientRect()
  menu.style.top = `${anchor.bottom + 2}px`
  menu.style.left = `${Math.max(4, Math.min(anchor.left, window.innerWidth - menu.offsetWidth - 4))}px`
}
function closeMenus() {
  root.value
    ?.querySelectorAll('details[open]')
    .forEach((element) => element.removeAttribute('open'))
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    flyout.value = false
    backstage.value = false
    closeMenus()
  }
  if (matchesShortcut(event, 'Ctrl+F1')) {
    event.preventDefault()
    collapsed.value = !collapsed.value
    flyout.value = false
  }
}
function outside(event: MouseEvent) {
  if (!root.value?.contains(event.target as Node)) {
    flyout.value = false
    closeMenus()
  }
}
function selectTab(id: string) {
  active.value = id
  if (collapsed.value) flyout.value = !flyout.value
}
function toggleCollapse() {
  collapsed.value = !collapsed.value
  flyout.value = false
}
async function run(id: string) {
  closeMenus()
  if (collapsed.value) flyout.value = false
  await commands.execute(id)
}
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    width.value = entry.contentRect.width
  })
  observer.observe(root.value!)
  window.addEventListener('keydown', keydown, true)
  window.addEventListener('pointerdown', outside)
  window.addEventListener('resize', closeMenus)
})
onUnmounted(() => {
  observer.disconnect()
  window.removeEventListener('keydown', keydown, true)
  window.removeEventListener('pointerdown', outside)
  window.removeEventListener('resize', closeMenus)
})
</script>
<template>
  <div ref="root" class="ribbon" :class="{ collapsed }">
    <nav class="ribbon-tabs" role="tablist">
      <button class="file-tab" @click="backstage = true">{{ t('file') }}</button>
      <button
        v-for="item in tabs"
        :key="item.id"
        role="tab"
        :aria-selected="tab.id === item.id"
        :class="{ active: tab.id === item.id, contextual: item.contextual }"
        @click="selectTab(item.id)"
        @dblclick="toggleCollapse"
      >
        {{ t(item.title) }}
      </button>
      <div class="ribbon-tabs-spacer" />
      <button
        class="collapse-button"
        :title="`${t('collapse')}  ${formatShortcut('Ctrl+F1')}`"
        :aria-label="t('collapse')"
        @click="toggleCollapse"
      >
        <Icon :name="collapsed ? 'chevron_down' : 'chevron_up'" :size="14" />
      </button>
    </nav>
    <div v-if="!collapsed || flyout" class="ribbon-body" :class="{ flyout: collapsed }">
      <section
        v-for="(group, index) in tab.groups"
        :key="group.id"
        class="ribbon-group"
        :data-level="levels[index]"
      >
        <details v-if="levels[index] === 3" class="group-menu" @toggle="place">
          <summary class="ribbon-button large">
            <Icon :name="command(group.items[0]).icon" :size="24" /><span>{{
              t(group.title)
            }}</span>
            <Icon name="chevron_down" :size="10" />
          </summary>
          <div class="ribbon-dropdown">
            <button
              v-for="item in group.items"
              :key="item.cmd"
              :disabled="!commands.enabled(command(item))"
              :class="{ checked: command(item).checked?.() }"
              @click="run(item.cmd)"
            >
              <Icon :name="command(item).icon" :size="16" />{{ t(command(item).title) }}
            </button>
          </div>
        </details>
        <div v-else class="group-items">
          <template
            v-for="(column, position) in columns(group.items, levels[index])"
            :key="position"
          >
            <div v-if="column.kind === 'large'" class="command-cell">
              <button
                class="ribbon-button large"
                :disabled="!commands.enabled(command(column.item))"
                :class="{ checked: command(column.item).checked?.() }"
                :aria-pressed="
                  command(column.item).checked ? command(column.item).checked!() : undefined
                "
                :aria-label="t(command(column.item).title)"
                :title="command(column.item).shortcut ? tooltip(column.item) : undefined"
                @click="run(column.item.cmd)"
              >
                <Icon :name="command(column.item).icon" :size="26" />
                <span>{{ t(command(column.item).title) }}</span>
                <small v-if="command(column.item).flag" class="wip-tag">{{ t('wip') }}</small>
              </button>
            </div>
            <div v-else class="command-stack" :class="column.size">
              <div v-for="item in column.items" :key="item.cmd" class="command-cell">
                <button
                  class="ribbon-button"
                  :class="[column.size, { checked: command(item).checked?.() }]"
                  :disabled="!commands.enabled(command(item))"
                  :aria-pressed="command(item).checked ? command(item).checked!() : undefined"
                  :aria-label="t(command(item).title)"
                  :title="command(item).shortcut ? tooltip(item) : undefined"
                  @click="run(item.cmd)"
                >
                  <Icon :name="command(item).icon" :size="16" /><span>{{
                    t(command(item).title)
                  }}</span>
                  <small v-if="command(item).flag" class="wip-tag">{{ t('wip') }}</small>
                </button>
                <details v-if="command(item).menu" class="split-menu" @toggle="place">
                  <summary :aria-label="`${t(command(item).title)} ${t('more')}`">
                    <Icon name="chevron_down" :size="10" />
                  </summary>
                  <div class="ribbon-dropdown">
                    <button
                      v-for="child in command(item).menu"
                      :key="child"
                      :disabled="!commands.enabled(commands.byId[child])"
                      @click="run(child)"
                    >
                      <Icon :name="commands.byId[child].icon" :size="16" />{{
                        t(commands.byId[child].title)
                      }}
                    </button>
                  </div>
                </details>
              </div>
            </div>
          </template>
        </div>
        <label>{{ t(group.title) }}</label>
      </section>
    </div>
    <Backstage v-if="backstage" @close="backstage = false" />
  </div>
</template>
