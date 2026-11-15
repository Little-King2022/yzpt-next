<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import {
  cacheDisplay,
  validCacheValue,
  type CacheMode,
  type SystemResources,
} from '../app/settings'

const store = useWorkbench()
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

async function load() {
  try {
    const [settingsResponse, resourceResponse] = await Promise.all([
      api().GET('/api/v1/settings'),
      api().GET('/api/v1/system/resources'),
    ])
    const settings = unwrap(settingsResponse)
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
onMounted(() => store.perform(load))
</script>
<template>
  <div class="settings-page">
    <h1>{{ t('settings') }}</h1>
    <div class="runtime-settings">
      <h2>{{ t('runtimeEnvironment') }}</h2>
      <dl class="property-list wide">
        <dt>{{ t('memory') }}</dt>
        <dd v-if="resources" class="mono memory-summary">
          {{ (resources.total_mb / 1024).toFixed(1) }} {{ t('unitGB') }} ·
          {{ t('availableMemory') }} {{ (resources.available_mb / 1024).toFixed(1) }}
          {{ t('unitGB') }}
        </dd>
        <dd v-else>—</dd>
        <dt>{{ t('processingCache') }}</dt>
        <dd class="cache-settings">
          <div class="segmented" :aria-label="t('processingCache')">
            <button
              :class="{ active: mode === 'auto' }"
              :aria-pressed="mode === 'auto'"
              :disabled="disabled"
              @click="save('auto')"
            >
              {{ t('cacheAuto') }}
            </button>
            <button
              :class="{ active: mode === 'manual' }"
              :aria-pressed="mode === 'manual'"
              :disabled="disabled"
              @click="save('manual')"
            >
              {{ t('cacheManual') }}
            </button>
          </div>
          <span v-if="display?.environmentTag" class="chip">{{ t('environmentVariable') }}</span>
          <div class="inline-control cache-value">
            <el-input-number
              v-if="display?.editable"
              v-model="manual"
              :min="display.min"
              :max="display.max"
              :precision="0"
              :disabled="disabled"
              controls-position="right"
              :aria-label="t('processingCache')"
              @change="save('manual')"
            />
            <output v-else class="mono">{{ display?.value ?? '—' }}</output>
            <span class="unit">{{ t('unitMB') }}</span>
            <span v-if="saving" class="spinner small" />
          </div>
        </dd>
      </dl>
    </div>
  </div>
</template>
<style scoped>
.runtime-settings {
  max-width: 640px;
  padding: 20px;
  background: var(--yz-panel);
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
}
h2 {
  font-size: 16px;
  margin: 0 0 20px;
}
.cache-settings {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.cache-value {
  margin-left: 4px;
}
output {
  min-width: 50px;
}
</style>
