<script setup lang="ts">
import { formatShortcut } from '../app/shortcuts'
import { computed, onMounted, ref } from 'vue'
import { api, unwrap } from '../api/client'
import { useAgent } from '../stores/agent'
import type { components } from '../api/schema'
import YSelect from '../ui/YSelect.vue'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import {
  cacheDisplay,
  validCacheValue,
  type CacheMode,
  type SystemResources,
} from '../app/settings'
import YSegmented from '../ui/YSegmented.vue'
import YNumber from '../ui/YNumber.vue'
import YSwitch from '../ui/YSwitch.vue'
import { useDeveloper } from '../stores/developer'
import { useSettingsDialog } from '../stores/settings'
import { useBot } from '../stores/bot'

const store = useWorkbench(),
  developer = useDeveloper(),
  agent = useAgent(),
  bot = useBot()
const voice = ref<components['schemas']['SettingsView']['deepseek_tts_voice']>('stella')
const savingChat = ref(false)
const voices = [
  { value: 'stella' as const, label: t('ttsStella') },
  { value: 'tide' as const, label: t('ttsTide') },
]
async function saveChat(body: components['schemas']['SettingsUpdate']) {
  savingChat.value = true
  try {
    const settings = await store.perform(async () =>
      unwrap(await api().PUT('/api/v1/settings', { body })),
    )
    if (!settings) return
    voice.value = settings.deepseek_tts_voice
    agent.webSearchEnabled = settings.agent_web_search
    if (!agent.webSearchEnabled) agent.deepSearch = false
  } finally {
    savingChat.value = false
  }
}
const resources = ref<SystemResources | null>(null),
  mode = ref<CacheMode>('auto')
const manual = ref<number>(),
  savedManual = ref<number>(),
  loading = ref(true),
  saving = ref(false)
const display = computed(() =>
  resources.value ? cacheDisplay(mode.value, resources.value, manual.value) : null,
)
const disabled = computed(
  () => loading.value || saving.value || !display.value || display.value.disabled,
)
const modes = computed(() => [
  { value: 'auto', label: t('cacheAuto') },
  { value: 'manual', label: t('cacheManual') },
])
async function openDeveloper() {
  if (await useSettingsDialog().close()) developer.show()
}
const gb = (mb: number) => (mb / 1024).toFixed(1)

async function load() {
  try {
    const [settingsResponse, resourceResponse] = await Promise.all([
      api().GET('/api/v1/settings'),
      api().GET('/api/v1/system/resources'),
    ])
    const settings = unwrap(settingsResponse)
    voice.value = settings.deepseek_tts_voice
    agent.webSearchEnabled = settings.agent_web_search
    resources.value = unwrap(resourceResponse)
    mode.value = settings.jobs?.gdal_cache_mode || 'auto'
    manual.value = savedManual.value = settings.jobs?.gdal_cache_mb ?? resources.value.auto_cache_mb
  } finally {
    loading.value = false
  }
}
async function save(nextMode: CacheMode) {
  if (disabled.value || !resources.value) return
  saving.value = true
  try {
    const saved = await store.perform(async () => {
      if (nextMode === 'manual' && !validCacheValue(manual.value, resources.value!.total_mb))
        throw new Error(t('cacheOutOfRange'))
      return unwrap(
        await api().PUT('/api/v1/settings', {
          body: { jobs: { gdal_cache_mode: nextMode, gdal_cache_mb: manual.value ?? null } },
        }),
      )
    })
    if (saved) {
      mode.value = saved.jobs?.gdal_cache_mode || 'auto'
      manual.value = savedManual.value = saved.jobs?.gdal_cache_mb ?? resources.value.auto_cache_mb
      await store.perform(async () => {
        resources.value = unwrap(await api().GET('/api/v1/system/resources'))
      })
    } else manual.value = savedManual.value
  } finally {
    saving.value = false
  }
}
function changeMode(value: string) {
  mode.value = value as CacheMode
  void save(mode.value)
}
onMounted(() => store.perform(load))
</script>
<template>
  <div class="settings-form runtime-settings">
    <h3>{{ t('agentChatSettings') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('webSearch') }}</span>
        <YSwitch
          :model-value="agent.webSearchEnabled"
          :aria-label="t('webSearch')"
          :disabled="loading || savingChat"
          @update:model-value="saveChat({ agent_web_search: $event })"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('ttsVoice') }}</span>
        <YSelect
          :model-value="voice"
          :options="voices"
          :aria-label="t('ttsVoice')"
          :disabled="loading || savingChat"
          @update:model-value="saveChat({ deepseek_tts_voice: $event })"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('botCloseToTray') }}</span>
        <YSwitch
          :model-value="bot.overview?.config.close_to_tray ?? true"
          :aria-label="t('botCloseToTray')"
          :disabled="loading"
          @update:model-value="store.perform(() => bot.saveConfig({ close_to_tray: $event }))"
        />
      </div>
    </div>
    <h3>{{ t('runtimeEnvironment') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('memory') }}</span>
        <span v-if="resources" class="memory-summary">
          <span class="meter" role="img" :aria-label="t('availableMemory')">
            <i
              :style="{
                width: `${Math.round((1 - resources.available_mb / resources.total_mb) * 100)}%`,
              }"
            />
          </span>
          <span class="figures"
            ><strong>{{ gb(resources.total_mb) }}</strong> {{ t('unitGB') }}
            <span class="muted"
              >{{ t('availableMemory') }} {{ gb(resources.available_mb) }} {{ t('unitGB') }}</span
            ></span
          >
        </span>
        <span v-else>—</span>
      </div>
      <div class="settings-row">
        <span>{{ t('processingCache') }}</span>
        <span class="cache-settings">
          <span v-if="display?.environmentTag" class="status-pill">{{
            t('environmentVariable')
          }}</span>
          <span v-if="saving" class="spinner small" />
          <YSegmented
            :model-value="mode"
            :options="modes"
            :disabled="disabled"
            :aria-label="t('processingCache')"
            @change="changeMode"
          />
          <YNumber
            v-if="display?.editable"
            v-model="manual"
            :min="display.min"
            :max="display.max"
            :step="256"
            :disabled="disabled"
            :unit="t('unitMB')"
            :aria-label="t('processingCache')"
            width="150px"
            @change="save('manual')"
          />
          <output v-else class="cache-value"
            >{{ display?.value ?? '—' }} <span class="unit">{{ t('unitMB') }}</span></output
          >
        </span>
      </div>
    </div>
    <h3>{{ t('developer') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('developerMode') }}</span>
        <span class="developer-settings">
          <button
            v-if="developer.enabled"
            class="button small"
            data-testid="developer-open"
            @click="openDeveloper"
          >
            <Icon name="bug" :size="14" />{{ t('developer')
            }}<kbd>{{ formatShortcut('Ctrl+Shift+D') }}</kbd>
          </button>
          <YSwitch
            v-model="developer.enabled"
            :aria-label="t('developerMode')"
            data-testid="developer-mode"
          />
        </span>
      </div>
    </div>
  </div>
</template>
<style scoped>
.developer-settings {
  display: flex;
  align-items: center;
  gap: 10px;
}
.developer-settings .button {
  gap: 6px;
}
.developer-settings kbd {
  font-family: var(--yz-mono);
  font-size: 10px;
  color: var(--yz-faint);
}
.memory-summary {
  display: flex;
  align-items: center;
  gap: 12px;
}
.meter {
  width: 120px;
  height: 6px;
  border-radius: 3px;
  background: var(--yz-hover);
  overflow: hidden;
}
.meter i {
  display: block;
  height: 100%;
  background: var(--yz-progress-fill);
}
.figures {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.figures .muted {
  margin-left: 6px;
}
.cache-settings {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 10px;
}
.cache-value {
  min-width: 150px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
</style>
