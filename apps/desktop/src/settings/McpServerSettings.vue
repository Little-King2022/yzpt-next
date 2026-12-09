<script setup lang="ts">
import { VisuallyHidden } from 'reka-ui'
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSwitch from '../ui/YSwitch.vue'

const props = defineProps<{ active: boolean }>()
const emit = defineEmits<{ 'dirty-change': [boolean]; 'saving-change': [boolean] }>()
const path = '/api/v1/mcp-server'
async function readState() {
  return unwrap(await api().GET(path))
}

const state = ref<Awaited<ReturnType<typeof readState>>>()
const portInput = ref('')
const pending = ref<'load' | 'enable' | 'disable' | 'port' | null>(null)
const requestError = ref('')
const tokenVisible = ref(false)
const busy = computed(() => pending.value !== null)
const portDirty = computed(() => !!state.value && String(state.value.port) !== portInput.value)
const parsedPort = computed(() => {
  if (!/^\d{1,5}$/.test(portInput.value)) return null
  const port = Number(portInput.value)
  return port >= 1024 && port <= 65_535 ? port : null
})
const portInvalid = computed(() => portDirty.value && parsedPort.value === null)
const portId = useId()
const portErrorId = useId()

const status = computed(() => {
  if (pending.value === 'enable' || (pending.value === 'port' && state.value?.enabled))
    return { key: 'mcpServerStarting', tone: 'pending' } as const
  if (pending.value === 'disable') return { key: 'mcpServerStopping', tone: 'pending' } as const
  if (pending.value === 'load') return { key: 'mcpServerConnecting', tone: 'pending' } as const
  if (requestError.value || !state.value)
    return { key: 'mcpServerUnavailable', tone: 'error' } as const
  if (!state.value.enabled) return { key: 'mcpServerStopped', tone: 'idle' } as const
  if (state.value.running) return { key: 'running', tone: 'running' } as const
  return { key: 'mcpServerFailed', tone: 'error' } as const
})
const alert = computed(() => requestError.value || state.value?.error)
const connected = computed(() => !requestError.value && !!state.value?.running)
const url = computed(() => (connected.value ? state.value?.url : null))
const token = computed(() => (connected.value ? state.value?.access_token : null))
const tokenDisplay = computed(() =>
  token.value ? (tokenVisible.value ? token.value : '••••••••••••••••') : '—',
)

async function load() {
  if (busy.value) return
  const keepPort = portDirty.value
  pending.value = 'load'
  requestError.value = ''
  try {
    const result = await readState()
    state.value = result
    if (!keepPort) portInput.value = String(result.port)
  } catch (error) {
    requestError.value = error instanceof Error ? error.message : t('mcpServerUnavailable')
  } finally {
    pending.value = null
  }
}

async function save(enabled: boolean, port: number, action: 'enable' | 'disable' | 'port') {
  if (busy.value) return
  const keepPort = action !== 'port' && portDirty.value
  pending.value = action
  emit('saving-change', true)
  requestError.value = ''
  tokenVisible.value = false
  try {
    const result = unwrap(await api().PUT(path, { body: { enabled, port } }))
    state.value = result
    if (!keepPort) portInput.value = String(result.port)
  } catch (error) {
    requestError.value = error instanceof Error ? error.message : t('error')
  } finally {
    pending.value = null
    emit('saving-change', false)
  }
}

function setEnabled(enabled: boolean) {
  if (state.value) void save(enabled, state.value.port, enabled ? 'enable' : 'disable')
}
function applyPort() {
  if (state.value && parsedPort.value !== null && portDirty.value)
    void save(state.value.enabled, parsedPort.value, 'port')
}
function retry() {
  if (requestError.value) void load()
  else if (state.value?.enabled) setEnabled(true)
}

type CopyTarget = 'url' | 'token' | 'config'
const copyStatus = ref<{ target: CopyTarget; success: boolean }>()
let copyTimer: number | undefined
let copyRevision = 0
function resetCopy() {
  copyRevision++
  window.clearTimeout(copyTimer)
  copyStatus.value = undefined
}
function copyIcon(target: CopyTarget) {
  if (copyStatus.value?.target !== target) return 'copy'
  return copyStatus.value.success ? 'checkmark' : 'warning'
}
async function copy(target: CopyTarget) {
  const endpoint = url.value
  if (!endpoint || busy.value) return
  let text = endpoint
  if (target !== 'url') {
    const accessToken = token.value
    if (!accessToken) return
    const server = {
      type: 'http',
      url: endpoint,
      headers: { Authorization: `Bearer ${accessToken}` },
    }
    text =
      target === 'token' ? accessToken : JSON.stringify({ mcpServers: { yzpt: server } }, null, 2)
  }
  resetCopy()
  const revision = copyRevision
  let success = false
  try {
    await navigator.clipboard.writeText(text)
    success = true
  } catch {
    // The clipboard may be unavailable while the app is in the background.
  }
  if (revision !== copyRevision) return
  copyStatus.value = { target, success }
  copyTimer = window.setTimeout(resetCopy, 2200)
}

watch(
  () => props.active,
  (active) => {
    tokenVisible.value = false
    resetCopy()
    if (active) void load()
  },
  { immediate: true },
)
watch(portDirty, (dirty) => emit('dirty-change', dirty))
onBeforeUnmount(resetCopy)
</script>

<template>
  <div class="mcp-settings">
    <section class="mcp-overview" :data-tone="status.tone" :aria-label="t('mcpServerLocal')">
      <span class="mcp-service-icon"><Icon name="plug_connected" :size="25" /></span>
      <div class="mcp-overview-label">
        <h3>{{ t('mcpServerLocal') }}</h3>
        <span class="mcp-status" data-testid="mcp-server-status" role="status">
          <span class="mcp-status-dot" aria-hidden="true" />
          {{ t(status.key) }}
        </span>
      </div>
      <YSwitch
        :model-value="state?.enabled ?? false"
        :disabled="busy || !state || !!requestError"
        :aria-label="t('mcpServerEnable')"
        data-testid="mcp-server-switch"
        @update:model-value="setEnabled"
      />
    </section>

    <div v-if="alert" class="mcp-alert">
      <div role="alert">
        <Icon name="warning" :size="17" />
        <span>{{ alert }}</span>
      </div>
      <button type="button" class="button small" :disabled="busy" @click="retry">
        {{ t('mcpServerRetry') }}
      </button>
    </div>

    <section class="mcp-connection" :aria-label="t('mcpServerClient')">
      <header class="mcp-connection-head">
        <h3>{{ t('mcpServerClient') }}</h3>
        <dl class="mcp-transport">
          <div>
            <dt>{{ t('mcpServerTransport') }}</dt>
            <dd>Streamable HTTP</dd>
          </div>
          <div>
            <dt>{{ t('mcpServerAuth') }}</dt>
            <dd>Bearer Token</dd>
          </div>
        </dl>
      </header>

      <dl class="mcp-fields">
        <div class="mcp-field">
          <dt>{{ t('mcpServerAddress') }}</dt>
          <dd class="mcp-value" :class="{ 'mcp-value-empty': !url }">
            <code dir="ltr" data-testid="mcp-server-url">{{ url ?? '—' }}</code>
            <button
              type="button"
              class="agent-icon-button"
              :aria-label="t('mcpServerCopyAddress')"
              :title="t('mcpServerCopyAddress')"
              :disabled="!url || busy"
              @click="copy('url')"
            >
              <Icon :name="copyIcon('url')" :size="15" />
            </button>
          </dd>
        </div>
        <div class="mcp-field">
          <dt>{{ t('mcpServerToken') }}</dt>
          <dd class="mcp-value" :class="{ 'mcp-value-empty': !token }">
            <code
              dir="ltr"
              data-testid="mcp-server-token"
              :class="{ 'mcp-token-masked': token && !tokenVisible }"
              >{{ tokenDisplay }}</code
            >
            <button
              type="button"
              class="agent-icon-button"
              :aria-label="t(tokenVisible ? 'mcpServerHideToken' : 'mcpServerShowToken')"
              :title="t(tokenVisible ? 'mcpServerHideToken' : 'mcpServerShowToken')"
              :aria-pressed="tokenVisible"
              :disabled="!token || busy"
              @click="tokenVisible = !tokenVisible"
            >
              <Icon :name="tokenVisible ? 'eye_off' : 'eye'" :size="15" />
            </button>
            <button
              type="button"
              class="agent-icon-button"
              :aria-label="t('mcpServerCopyToken')"
              :title="t('mcpServerCopyToken')"
              :disabled="!token || busy"
              @click="copy('token')"
            >
              <Icon :name="copyIcon('token')" :size="15" />
            </button>
          </dd>
        </div>
      </dl>

      <footer class="mcp-config">
        <Icon name="code" :size="19" />
        <div>
          <strong>{{ t('mcpServerConfig') }}</strong>
          <p>{{ t('mcpServerConfigHint') }}</p>
        </div>
        <button
          type="button"
          class="button primary small mcp-copy-config"
          :disabled="!url || !token || busy"
          @click="copy('config')"
        >
          <Icon :name="copyIcon('config')" :size="14" />
          {{
            t(
              copyStatus?.target === 'config' && copyStatus.success
                ? 'copied'
                : 'mcpServerCopyConfig',
            )
          }}
        </button>
      </footer>
    </section>

    <details
      class="mcp-port"
      data-testid="mcp-server-port-settings"
      :open="alert ? true : undefined"
    >
      <summary>
        <span>{{ t('mcpServerListenPort') }}</span>
        <code>{{ state?.port ?? '—' }}</code>
        <Icon name="chevron_down" :size="14" />
      </summary>
      <form class="mcp-port-form" @submit.prevent="applyPort">
        <label :for="portId">{{ t('mcpServerPort') }}</label>
        <input
          :id="portId"
          v-model="portInput"
          class="control"
          type="text"
          inputmode="numeric"
          :disabled="!state || busy || !!requestError"
          :aria-invalid="portInvalid"
          :aria-describedby="portInvalid ? portErrorId : undefined"
        />
        <button
          type="submit"
          class="button small"
          :disabled="!state || busy || !!requestError || !portDirty || portInvalid"
        >
          {{ t('apply') }}
        </button>
        <span v-if="portInvalid" :id="portErrorId" class="mcp-port-error">{{
          t('mcpServerInvalidPort')
        }}</span>
      </form>
    </details>

    <VisuallyHidden aria-live="polite">
      {{ copyStatus ? t(copyStatus.success ? 'copied' : 'copyFailed') : '' }}
    </VisuallyHidden>
  </div>
</template>

<style scoped>
.mcp-settings {
  max-width: 668px;
  display: grid;
  gap: 14px;
  margin: 12px auto 0;
}
.mcp-overview {
  --status-ink: var(--yz-muted);
  --status-surface: var(--yz-subtle);
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 15px;
  min-height: 88px;
  padding: 16px 19px 16px 16px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-xl);
  background:
    radial-gradient(
      ellipse at 0 0,
      color-mix(in srgb, var(--yz-accent-soft) 70%, transparent),
      transparent 72%
    ),
    var(--yz-panel);
}
.mcp-service-icon {
  display: grid;
  width: 48px;
  height: 48px;
  place-items: center;
  border: 1px solid color-mix(in srgb, var(--yz-accent) 15%, var(--yz-border));
  border-radius: var(--yz-radius-xl);
  background: color-mix(in srgb, var(--yz-accent-soft) 75%, var(--yz-panel));
  color: var(--yz-accent);
}
h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}
.mcp-overview-label {
  min-width: 0;
  display: grid;
  justify-items: start;
  gap: 6px;
}
.mcp-overview[data-tone='running'] {
  --status-ink: var(--yz-accent);
  --status-surface: var(--yz-accent-soft);
  border-color: color-mix(in srgb, var(--yz-accent) 23%, var(--yz-border));
}
.mcp-overview[data-tone='pending'] {
  --status-ink: var(--yz-info);
  --status-surface: var(--yz-info-soft);
}
.mcp-overview[data-tone='error'] {
  --status-ink: var(--yz-danger);
  --status-surface: var(--yz-danger-soft);
}
.mcp-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 21px;
  padding: 0 8px;
  border-radius: 999px;
  color: var(--status-ink);
  background: var(--status-surface);
  font-size: var(--yz-fs-xs);
  font-weight: 600;
}
.mcp-status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.mcp-alert,
.mcp-alert > div {
  display: flex;
  align-items: center;
  gap: 10px;
}
.mcp-alert {
  justify-content: space-between;
  padding: 8px 12px;
  border: 1px solid color-mix(in srgb, var(--yz-danger) 24%, var(--yz-border));
  border-radius: var(--yz-radius-lg);
  background: var(--yz-danger-soft);
  color: var(--yz-danger);
}
.mcp-alert span {
  overflow-wrap: anywhere;
}
.mcp-connection,
.mcp-port {
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-xl);
  background: var(--yz-panel);
}
.mcp-connection-head {
  padding: 16px 18px 0;
}
.mcp-transport {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 28px;
  margin: 11px 0 0;
  padding: 0 0 13px;
  border-bottom: 1px solid var(--yz-border);
}
.mcp-transport > div {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
dt {
  color: var(--yz-muted);
  font-size: var(--yz-fs-sm);
}
.mcp-transport dd {
  margin: 0;
  font-size: var(--yz-fs-sm);
  font-weight: 600;
}
.mcp-fields {
  display: grid;
  gap: 11px;
  margin: 0;
  padding: 14px 18px 15px;
}
.mcp-field {
  display: grid;
  grid-template-columns: 78px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
}
.mcp-value {
  display: flex;
  align-items: center;
  min-height: 36px;
  gap: 2px;
  min-width: 0;
  margin: 0;
  padding: 2px 3px 2px 11px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
}
.mcp-value code,
.mcp-port code,
.mcp-port input {
  font-family: var(--yz-mono);
  font-size: var(--yz-fs-sm);
  font-variant-numeric: tabular-nums;
}
.mcp-value code {
  flex: 1;
  min-width: 0;
  padding: 3px 0;
  overflow: auto hidden;
  white-space: nowrap;
  scrollbar-width: thin;
  user-select: text;
}
.mcp-value-empty {
  color: var(--yz-faint);
}
.mcp-token-masked {
  color: var(--yz-muted);
  letter-spacing: 1.2px;
}
.mcp-value button {
  flex: 0 0 29px;
  width: 29px;
  height: 29px;
}
.mcp-config {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
  padding: 12px 18px;
  border-top: 1px solid var(--yz-border);
  border-radius: 0 0 var(--yz-radius-xl) var(--yz-radius-xl);
  background: color-mix(in srgb, var(--yz-subtle) 70%, var(--yz-panel));
}
.mcp-config > .icon {
  color: var(--yz-accent);
}
.mcp-config strong {
  font-size: var(--yz-fs-sm);
  font-weight: 650;
}
.mcp-config p {
  margin: 2px 0 0;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
}
.mcp-copy-config {
  min-height: 30px;
  padding-inline: 11px;
  border-radius: var(--yz-radius-lg);
  white-space: nowrap;
}
.mcp-copy-config:disabled {
  border-color: var(--yz-border);
  background: var(--yz-panel);
  color: var(--yz-muted);
  opacity: 1;
}
.mcp-port summary {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 10px;
  min-height: 43px;
  padding: 7px 16px;
  cursor: pointer;
  border-radius: var(--yz-radius-xl);
  list-style: none;
  font-size: var(--yz-fs-sm);
  font-weight: 600;
}
.mcp-port summary::marker,
.mcp-port summary::-webkit-details-marker {
  display: none;
}
.mcp-port summary:hover {
  background: var(--yz-subtle);
}
.mcp-port summary code,
.mcp-port summary .icon {
  color: var(--yz-muted);
}
.mcp-port[open] summary .icon {
  transform: rotate(180deg);
}
.mcp-port-form {
  display: grid;
  grid-template-columns: auto minmax(80px, 120px) auto;
  justify-content: start;
  align-items: center;
  gap: 8px 10px;
  padding: 0 16px 12px;
}
.mcp-port-form .control {
  appearance: none;
  width: 100%;
  min-width: 0;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--yz-border-strong);
  border-radius: var(--yz-radius-lg);
  background: var(--yz-subtle);
  color: var(--yz-text);
  text-align: center;
  transition:
    border-color 140ms var(--yz-ease),
    background 140ms var(--yz-ease);
}
.mcp-port-form .control:focus-visible {
  outline: 2px solid var(--yz-accent);
  outline-offset: 1px;
  border-color: var(--yz-accent);
  background: var(--yz-panel);
}
.mcp-port-form .control:disabled {
  cursor: default;
  border-color: var(--yz-border);
  background: var(--yz-subtle);
  color: var(--yz-faint);
}
.mcp-port-form .control[aria-invalid='true'] {
  border-color: var(--yz-danger);
}
.mcp-port-form .control[aria-invalid='true']:focus-visible {
  outline-color: var(--yz-danger);
}
.mcp-port-form .button {
  min-height: 28px;
  border-radius: var(--yz-radius-lg);
}
.mcp-port-error {
  grid-column: 2 / -1;
  color: var(--yz-danger);
  font-size: var(--yz-fs-xs);
}
</style>
