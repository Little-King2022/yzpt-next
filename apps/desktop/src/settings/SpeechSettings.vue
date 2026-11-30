<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useSpeechModel } from '../stores/speech'
import { useWorkbench } from '../stores/workbench'
import { t } from '../app/i18n'
import { formatBytes } from '../shell/telemetry'
import Icon from '../app/Icon.vue'

const model = useSpeechModel(), workbench = useWorkbench()
const labels = { missing: 'speechMissing', installed: 'speechInstalled', disabled: 'speechDisabled',
  downloading: 'speechDownloading', verifying: 'speechVerifying', failed: 'failed' } as const
const percent = computed(() => {
  const status = model.status
  return status?.state === 'downloading' && status.download_bytes
    ? Math.floor(100 * (status.downloaded_bytes ?? 0) / status.download_bytes) : undefined
})
const refresh = () => workbench.perform(model.refresh)
onMounted(refresh)
watch(() => model.installing, (active, _, cleanup) => {
  if (!active) return
  let stopped = false
  let timer: ReturnType<typeof setTimeout>
  async function poll() {
    await refresh()
    if (!stopped) timer = setTimeout(poll, 850)
  }
  timer = setTimeout(poll, 850)
  cleanup(() => { stopped = true; clearTimeout(timer) })
}, { immediate: true })
onMounted(() => window.addEventListener('focus', refresh))
onBeforeUnmount(() => window.removeEventListener('focus', refresh))
</script>

<template>
  <div class="settings-form speech-settings">
    <h3>{{ t('speechModel') }}</h3>
    <div class="settings-group">
      <div class="settings-row speech-row">
        <Icon name="mic" :size="20" />
        <div class="speech-details">
          <strong>SenseVoice-Small</strong>
          <span v-if="model.status" class="muted">
            {{ t(labels[model.status.state]) }}
            <template v-if="model.status.source === 'bundled'"> · {{ t('speechBundled') }}</template>
            <template v-if="model.status.source === 'external'"> · {{ t('speechExternal') }}</template>
            <template v-if="model.status.size_bytes"> · {{ formatBytes(model.status.size_bytes) }}</template>
            <template v-else-if="model.status.state === 'downloading' && model.status.downloaded_bytes">
              · {{ formatBytes(model.status.downloaded_bytes) }}<template v-if="percent !== undefined"> · {{ percent }}%</template>
            </template>
          </span>
          <span v-if="model.status?.reason && ['failed','installed'].includes(model.status.state)" role="status">{{ model.status.reason }}</span>
        </div>
        <template v-if="model.status && !model.installing">
          <button v-if="model.status.state === 'installed'" class="button small" :disabled="model.pending" @click="workbench.perform(model.remove)">
            {{ t(model.status.source === 'managed' ? 'remove' : 'invalidate') }}
          </button>
          <button v-else class="button primary small" :disabled="model.pending" @click="workbench.perform(model.install)">
            {{ t(model.status.state === 'disabled' ? 'restore' : model.status.state === 'failed' ? 'speechRetry' : 'speechDownload') }}
          </button>
        </template>
      </div>
      <progress v-if="model.installing" :value="percent" max="100" :aria-label="t('speechDownload')" />
    </div>
  </div>
</template>

<style scoped>
.speech-row { display: flex; align-items: center; gap: 12px; }
.speech-row > .icon { color: var(--yz-accent); }
.speech-details { display: grid; gap: 3px; flex: 1; min-width: 0; overflow-wrap: anywhere; }
.speech-details .muted { font-size: var(--yz-fs-sm); }
.speech-settings progress { width: 100%; display: block; height: 4px; accent-color: var(--yz-accent); }
</style>
