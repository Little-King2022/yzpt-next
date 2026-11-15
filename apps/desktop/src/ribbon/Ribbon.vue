<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ribbon, groupLevels } from './manifest'
import { useCommands } from '../app/commands'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
const commands = useCommands(),
  store = useWorkbench()
const active = ref('project'),
  collapsed = ref(false),
  flyout = ref(false),
  backstage = ref(false),
  root = ref<HTMLElement>(),
  width = ref(1400)
const tabs = computed(() => [
  ...ribbon,
  ...(store.activeDataset?.data.kind === 'raster'
    ? [{ id: 'image-tools', title: 'render' as const, groups: [ribbon[0].groups[3]] }]
    : []),
])
const tab = computed(() => tabs.value.find((item) => item.id === active.value) || tabs.value[0])
const levels = computed(() => groupLevels(tab.value.groups, width.value - 40))
let observer: ResizeObserver
function keydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    flyout.value = false
    backstage.value = false
    root.value
      ?.querySelectorAll('details[open]')
      .forEach((element) => element.removeAttribute('open'))
  }
  if (event.ctrlKey && event.key === 'F1') {
    event.preventDefault()
    collapsed.value = !collapsed.value
    flyout.value = false
  }
  commands.keydown(event)
}
function outside(event: MouseEvent) {
  if (!root.value?.contains(event.target as Node)) {
    flyout.value = false
    root.value
      ?.querySelectorAll('details[open]')
      .forEach((element) => element.removeAttribute('open'))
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
function backstageCommand(id: string) {
  void commands.execute(id)
  backstage.value = false
}
function openRecent(path: string) {
  void store.perform(() => store.openRecentWorkspace(path))
  backstage.value = false
}
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    width.value = entry.contentRect.width
  })
  observer.observe(root.value!)
  window.addEventListener('keydown', keydown, true)
  window.addEventListener('pointerdown', outside)
})
onUnmounted(() => {
  observer.disconnect()
  window.removeEventListener('keydown', keydown, true)
  window.removeEventListener('pointerdown', outside)
})
</script>
<template>
  <div ref="root" class="ribbon">
    <nav class="ribbon-tabs" role="tablist">
      <button class="file-tab" @click="backstage = !backstage">{{ t('file') }}</button>
      <button
        v-for="item in tabs"
        :key="item.id"
        role="tab"
        :aria-selected="active === item.id"
        :class="{ active: active === item.id, contextual: item.id === 'image-tools' }"
        @click="selectTab(item.id)"
        @dblclick="toggleCollapse"
      >
        {{ t(item.title) }}
      </button>
      <button
        class="collapse-button"
        :title="`${t('collapse')} Ctrl+F1`"
        :aria-label="t('collapse')"
        @click="toggleCollapse"
      >
        <Icon name="chevron_up" :size="16" />
      </button>
    </nav>
    <div v-if="!collapsed || flyout" class="ribbon-content" :class="{ flyout: collapsed }">
      <section
        v-for="(group, index) in tab.groups"
        :key="group.id"
        class="ribbon-group"
        :data-level="levels[index]"
      >
        <details v-if="levels[index] === 3" class="group-menu">
          <summary><Icon name="apps" :size="28" />{{ t(group.title) }}</summary>
          <div class="group-dropdown">
            <button
              v-for="id in group.commands.filter((id) => commands.byId[id].flag !== 'hidden')"
              :key="id"
              :disabled="!commands.enabled(commands.byId[id])"
              @click="commands.execute(id)"
            >
              <Icon :name="commands.byId[id].icon" />{{ t(commands.byId[id].title) }}
            </button>
          </div>
        </details>
        <div v-else class="group-items">
          <div
            v-for="id in group.commands.filter((id) => commands.byId[id].flag !== 'hidden')"
            :key="id"
            class="command-container"
          >
            <button
              :disabled="!commands.enabled(commands.byId[id])"
              :title="
                levels[index] === 2
                  ? `${t(commands.byId[id].title)} ${commands.byId[id].shortcut || ''}`
                  : undefined
              "
              :aria-label="t(commands.byId[id].title)"
              :class="{
                pressed: id === `plot.${store.tool}` || (id === 'plot.snap' && store.snapping),
              }"
              @click="commands.execute(id)"
            >
              <Icon :name="commands.byId[id].icon" :size="levels[index] === 0 ? 30 : 18" /><span
                v-if="levels[index] !== 2"
                >{{ t(commands.byId[id].title) }}</span
              >
              <small v-if="commands.byId[id].flag" class="status-tag">{{ t('wip') }}</small>
            </button>
            <details v-if="commands.byId[id].menu" class="split-menu">
              <summary
                :aria-label="`${t(commands.byId[id].title)} ${t('more')}`"
                :title="`${t(commands.byId[id].title)} ${t('more')}`"
              >
                <Icon name="chevron_down" :size="12" />
              </summary>
              <div class="group-dropdown">
                <button
                  v-for="child in commands.byId[id].menu"
                  :key="child"
                  :disabled="!commands.enabled(commands.byId[child])"
                  @click="commands.execute(child)"
                >
                  <Icon :name="commands.byId[child].icon" :size="18" />{{
                    t(commands.byId[child].title)
                  }}
                </button>
              </div>
            </details>
          </div>
        </div>
        <label>{{ t(group.title) }}</label>
      </section>
    </div>
    <div v-if="backstage" class="backstage">
      <aside>
        <button class="back-button" :aria-label="t('close')" @click="backstage = false">
          <Icon name="arrow_left" :size="28" /></button
        ><button
          v-for="id in [
            'project.new',
            'project.open',
            'project.properties',
            'project.close',
            'data.raster',
            'plot.export',
            'system.about',
          ]"
          :key="id"
          :disabled="!commands.enabled(commands.byId[id])"
          @click="backstageCommand(id)"
        >
          {{ t(commands.byId[id].title) }}
        </button>
      </aside>
      <section>
        <h2>{{ t('workspace') }}</h2>
        <div class="backstage-actions">
          <button @click="backstageCommand('project.new')">
            <Icon name="folder_add" :size="36" />{{ t('newProject') }}</button
          ><button @click="backstageCommand('project.open')">
            <Icon name="folder_open" :size="36" />{{ t('openProject') }}
          </button>
        </div>
        <h3>{{ t('recent') }}</h3>
        <button
          v-for="path in store.recent"
          :key="path"
          class="recent-path"
          @click="openRecent(path)"
        >
          <Icon name="folder" />{{ path }}
        </button>
      </section>
    </div>
  </div>
</template>
