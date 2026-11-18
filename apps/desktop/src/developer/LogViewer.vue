<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSegmented from '../ui/YSegmented.vue'
import { filterLog, parseLog, type LogLevel } from './logLines'

const props = defineProps<{
  load: (limit: number) => Promise<{ lines: string[]; file?: string | null }>
  openFolder?: () => Promise<void>
}>()
const raw = ref<string[]>([]),
  file = ref(''),
  error = ref(''),
  loading = ref(false),
  follow = ref(true),
  level = ref<LogLevel>('debug'),
  query = ref(''),
  limit = ref(1000)
const viewport = ref<HTMLElement>()
const lines = computed(() => filterLog(parseLog(raw.value), level.value, query.value))
const levels = computed(() => [
  { value: 'debug', label: t('all') },
  { value: 'info', label: 'INFO' },
  { value: 'warning', label: 'WARN' },
  { value: 'error', label: 'ERROR' },
])
let timer: ReturnType<typeof setInterval> | undefined

async function refresh() {
  if (loading.value) return
  loading.value = true
  const element = viewport.value
  const atBottom = !element || element.scrollHeight - element.scrollTop - element.clientHeight < 24
  try {
    const result = await props.load(limit.value)
    raw.value = result.lines
    file.value = result.file || ''
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause)
  } finally {
    loading.value = false
  }
  if (atBottom) {
    await nextTick()
    viewport.value?.scrollTo({ top: viewport.value.scrollHeight })
  }
}
async function copy() {
  await navigator.clipboard.writeText(lines.value.map((line) => line.text).join('\n'))
}
watch(
  follow,
  (value) => {
    clearInterval(timer)
    if (value) timer = setInterval(() => void refresh(), 2000)
  },
  { immediate: true },
)
watch(limit, () => void refresh())
onMounted(refresh)
onUnmounted(() => clearInterval(timer))
</script>
<template>
  <div class="dev-log">
    <div class="dev-toolbar">
      <YSegmented
        :model-value="level"
        :options="levels"
        size="sm"
        :aria-label="t('devLogLevel')"
        @change="(value) => (level = value as LogLevel)"
      />
      <label class="search-box">
        <Icon name="search" :size="14" />
        <input v-model="query" :placeholder="t('search')" :aria-label="t('search')" />
      </label>
      <span class="dev-file mono" :title="file">{{ file }}</span>
      <span class="dev-count mono">{{ lines.length }} / {{ raw.length }}</span>
      <select v-model.number="limit" class="dev-select" :aria-label="t('devLogLimit')">
        <option :value="500">500</option>
        <option :value="1000">1000</option>
        <option :value="5000">5000</option>
      </select>
      <button
        class="icon-button"
        :class="{ active: follow }"
        :title="follow ? t('devPause') : t('devFollow')"
        :aria-label="follow ? t('devPause') : t('devFollow')"
        :aria-pressed="follow"
        @click="follow = !follow"
      >
        <Icon :name="follow ? 'pause' : 'play'" :size="16" />
      </button>
      <button class="icon-button" :title="t('refresh')" :aria-label="t('refresh')" @click="refresh">
        <Icon name="arrow_sync" :size="16" />
      </button>
      <button class="icon-button" :title="t('copy')" :aria-label="t('copy')" @click="copy">
        <Icon name="copy" :size="16" />
      </button>
      <button
        v-if="openFolder"
        class="icon-button"
        :title="t('devOpenFolder')"
        :aria-label="t('devOpenFolder')"
        @click="openFolder"
      >
        <Icon name="folder_open" :size="16" />
      </button>
    </div>
    <div v-if="error" class="dev-error">{{ error }}</div>
    <div ref="viewport" class="dev-lines" data-testid="dev-log-lines">
      <div v-if="!lines.length && !loading" class="dev-empty">
        <Icon name="document" :size="24" /><span>{{ t('devNoLogs') }}</span>
      </div>
      <div v-for="line in lines" :key="line.index" class="dev-line" :class="line.level">
        {{ line.text }}
      </div>
    </div>
  </div>
</template>
