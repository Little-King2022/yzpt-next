<script setup lang="ts">
import { nextTick, watch, ref } from 'vue'
import { format, t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { useWorkbench } from '../stores/workbench'
import WebSiteIcon from './WebSiteIcon.vue'
import type { WebSource } from './webSources'

const props = defineProps<{ sources: WebSource[]; selected?: number }>()
defineEmits<{ close: [] }>()
const list = ref<HTMLElement>()
const workbench = useWorkbench()
function open(url: string) {
  void workbench.perform(() => window.yzpt.shell.openExternal(url))
}
function dateLabel(publishedAt: string) {
  if (!publishedAt) return ''
  const chinese = /(\d{1,2})\s+(\d{1,2})月\s+(\d{4})/.exec(publishedAt)
  if (chinese) return `${chinese[3]}/${chinese[2]}/${chinese[1]}`
  const date = new Date(publishedAt.replace(/^[^\d]*,\s*/, ''))
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString('zh-CN')
}
watch(() => props.selected, async (number) => {
  if (!number) return
  await nextTick()
  list.value?.querySelector<HTMLElement>(`[data-source="${number}"]`)?.focus()
}, { immediate: true })
</script>

<template>
  <div class="web-source-panel">
    <header>
      <h3>{{ t('webSources') }} <span>{{ sources.length }}</span></h3>
      <button type="button" class="agent-icon-button small" :aria-label="t('close')" :title="t('close')" @click="$emit('close')">
        <Icon name="dismiss" :size="15" />
      </button>
    </header>
    <ol ref="list">
      <li v-for="(source, index) in sources" :key="source.url">
        <a :href="source.url" :data-source="index + 1" :class="{ selected: selected === index + 1 }" @click.prevent="open(source.url)">
          <span class="web-source-meta">
            <WebSiteIcon :origin="source.origin" :icon-url="source.iconUrl" />
            <span>{{ source.site }}</span>
            <time v-if="dateLabel(source.publishedAt)">{{ dateLabel(source.publishedAt) }}</time>
            <span class="web-source-number" :aria-label="format('webCitation', index + 1)">{{ index + 1 }}</span>
          </span>
          <strong>{{ source.title }}</strong>
          <span v-if="source.snippet" class="web-source-snippet">{{ source.snippet }}</span>
        </a>
      </li>
    </ol>
  </div>
</template>

<style scoped>
.web-source-panel header, .web-source-meta { display: flex; align-items: center; gap: 8px; }
.web-source-panel header { justify-content: space-between; padding: 3px 2px 11px; }
h3 { margin: 0; font-size: 15px; }
h3 span { color: var(--yz-muted); font-size: 12px; font-weight: 500; margin-left: 5px; }
ol { margin: 0; padding: 0; list-style: none; display: grid; gap: 8px; }
a {
  display: grid; gap: 6px; padding: 10px 11px; border-radius: var(--yz-radius);
  border: 1px solid var(--yz-border); color: var(--yz-text); text-decoration: none;
  background: var(--yz-panel); overflow-wrap: anywhere;
}
a:hover, a:focus-visible, a.selected { border-color: var(--yz-accent); background: var(--yz-subtle); }
.web-source-meta { color: var(--yz-muted); font-size: 11px; }
.web-source-meta time { border-inline-start: 1px solid var(--yz-border); padding-inline-start: 8px; }
.web-source-number { margin-left: auto; }
strong { font-size: 13px; line-height: 1.5; }
.web-source-snippet {
  color: var(--yz-muted); font-size: 12px; line-height: 1.55;
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden;
}
</style>
