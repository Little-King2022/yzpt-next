<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { confirmAction } from '../app/confirm'
import { format, t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSwitch from '../ui/YSwitch.vue'
import YNumber from '../ui/YNumber.vue'
import { useWorkbench } from '../stores/workbench'
import { useBot } from '../stores/bot'

const workbench = useWorkbench()
const bot = useBot()

const testText = ref(t('wechatTestDefault'))
const sendingTest = ref(false)
const probing = ref(false)
const burstSeconds = ref(2.5)
const countdown = ref(0)
let pollTimer: ReturnType<typeof setInterval> | undefined
let tickTimer: ReturnType<typeof setInterval> | undefined

function computeRemainingSeconds(expiresAt?: number | null) {
  if (!expiresAt) return 0
  return Math.max(0, Math.round(expiresAt - Date.now() / 1000))
}

function syncLocal() {
  if (!bot.wechat) return
  burstSeconds.value = bot.wechat.burst_idle_seconds
  countdown.value = bot.wechat.bind_window_open
    ? computeRemainingSeconds(bot.wechat.bind_expires_at)
    : 0
}

onMounted(() => {
  void workbench.perform(async () => {
    await bot.loadWechat()
    syncLocal()
  })
  tickTimer = setInterval(() => {
    if (countdown.value > 0) countdown.value = Math.max(0, countdown.value - 1)
  }, 1000)
})

watch(
  () => bot.wechat,
  () => syncLocal(),
)

function stopQrPoll() {
  clearInterval(pollTimer)
  pollTimer = undefined
}

function startQrPoll(qrcode: string) {
  stopQrPoll()
  pollTimer = setInterval(async () => {
    if (!bot.qrSession || bot.qrSession.qrcode !== qrcode) return stopQrPoll()
    try {
      const result = await bot.pollWechatQr(qrcode)
      if (result.status === 'confirmed') {
        stopQrPoll()
        ElMessage.success(t('wechatConnected'))
      } else if (result.status === 'expired' || result.status === 'canceled') {
        stopQrPoll()
      }
    } catch {
      // Transient network poll error; retry on next tick.
    }
  }, 2000)
}

onBeforeUnmount(() => {
  stopQrPoll()
  clearInterval(tickTimer)
})

const connected = computed(
  () => !!bot.wechat?.authenticated && !bot.wechat?.token_expired && !!bot.wechat?.enabled,
)
const ownerIds = computed(() => bot.wechat?.owner_ids ?? [])
const unknownSenders = computed(() => bot.wechat?.unknown_senders ?? [])

const stateLabel = computed(() => {
  if (bot.wechat?.token_expired) return t('wechatExpired')
  if (connected.value) return t('wechatOnline')
  return t('wechatOffline')
})

const qrStatusLabel = computed(() => {
  const status = bot.qrSession?.status
  if (status === 'scaned') return t('wechatScanned')
  if (status === 'expired') return t('wechatExpired')
  return t('wechatWaitingScan')
})

async function beginLogin() {
  await workbench.perform(async () => {
    const started = await bot.startWechatQr()
    startQrPoll(started.qrcode)
  })
}

async function handleLogout() {
  try {
    await confirmAction(t('wechatLogoutConfirm'), '', {
      confirmButtonText: t('wechatLogout'),
      cancelButtonText: t('cancel'),
      type: 'warning',
      confirmButtonClass: 'el-button--danger',
    })
  } catch {
    return
  }
  stopQrPoll()
  await workbench.perform(() => bot.logoutWechat())
}

async function handleProbe() {
  probing.value = true
  try {
    await workbench.perform(() => bot.probeWechat())
  } finally {
    probing.value = false
  }
}

async function handleSendTest() {
  if (!testText.value.trim() || sendingTest.value) return
  sendingTest.value = true
  try {
    await workbench.perform(async () => {
      await bot.sendWechatTest(testText.value.trim())
      ElMessage.success(t('wechatSent'))
    })
  } finally {
    sendingTest.value = false
  }
}
</script>

<template>
  <div class="settings-form wechat-settings">
    <h3 class="wechat-section-title"><Icon name="wechat" :size="16" class="wechat-brand-icon" />{{ t('wechatChannel') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('wechatChannel') }}</span>
        <span class="with-status">
          <span
            class="status-pill"
            :class="{ ok: connected }"
          >
            {{ stateLabel }}
          </span>
          <YSwitch
            :model-value="bot.wechat?.enabled ?? false"
            :aria-label="t('wechatChannel')"
            @update:model-value="workbench.perform(() => bot.patchWechat({ enabled: $event }))"
          />
        </span>
      </div>

      <div class="settings-row">
        <span>{{ t('settingsConnection') }}</span>
        <span class="with-status">
          <span v-if="bot.wechat?.ilink_bot_id" class="mono muted">{{ bot.wechat.ilink_bot_id }}</span>
          <button
            v-if="!bot.wechat?.authenticated || bot.wechat?.token_expired"
            type="button"
            class="button small primary"
            data-testid="wechat-qr-login"
            @click="beginLogin"
          >
            <Icon name="camera" :size="14" />{{ t('wechatLogin') }}
          </button>
          <template v-else>
            <button
              type="button"
              class="button small"
              :disabled="probing"
              @click="handleProbe"
            >
              <Icon name="arrow_sync" :size="14" />{{ t('wechatProbe') }}
            </button>
            <button
              type="button"
              class="button small danger"
              @click="handleLogout"
            >
              {{ t('wechatLogout') }}
            </button>
          </template>
        </span>
      </div>

      <div v-if="bot.qrSession" class="wechat-qr-box">
        <img
          :src="bot.qrSession.qrcode_image_data_url"
          :alt="t('wechatLogin')"
          class="wechat-qr-img"
        />
        <div class="wechat-qr-meta">
          <span class="status-pill" :class="{ ok: bot.qrSession.status === 'scaned' }">
            {{ qrStatusLabel }}
          </span>
          <button type="button" class="button small" @click="beginLogin">
            <Icon name="arrow_clockwise" :size="14" />{{ t('refresh') }}
          </button>
        </div>
      </div>

      <div class="settings-row">
        <span>{{ t('wechatBurstIdle') }}</span>
        <YNumber
          v-model="burstSeconds"
          :min="0.5"
          :max="15"
          :step="0.5"
          :unit="t('wechatUnitSec')"
          :aria-label="t('wechatBurstIdle')"
          width="140px"
          @change="workbench.perform(() => bot.patchWechat({ burst_idle_seconds: burstSeconds }))"
        />
      </div>
    </div>

    <h3>{{ t('wechatOwners') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('wechatOwners') }}</span>
        <span class="wechat-owner-chips">
          <template v-if="ownerIds.length">
            <span v-for="ownerId in ownerIds" :key="ownerId" class="status-tag mono owner-chip">
              {{ ownerId }}
              <button
                type="button"
                class="owner-remove"
                :aria-label="t('remove')"
                :title="t('remove')"
                @click="workbench.perform(() => bot.removeOwner(ownerId))"
              >
                <Icon name="dismiss" :size="11" />
              </button>
            </span>
          </template>
          <span v-else class="status-pill">{{ t('wechatNoOwner') }}</span>
        </span>
      </div>
      <div class="settings-row">
        <span>{{ t('wechatBindWindow') }}</span>
        <span class="with-status">
          <span v-if="countdown > 0" class="status-pill ok">
            {{ format('wechatBindingCountdown', countdown) }}
          </span>
          <button
            type="button"
            class="button small"
            :disabled="!bot.wechat?.authenticated"
            data-testid="wechat-open-bind"
            @click="workbench.perform(() => bot.openWechatBind(600))"
          >
            {{ t('wechatOpenBind') }}
          </button>
        </span>
      </div>
      <div v-if="bot.wechat?.authenticated && ownerIds.length" class="settings-row">
        <span>{{ t('wechatTestPrompt') }}</span>
        <span class="wechat-test-bar">
          <el-input v-model="testText" maxlength="500" :aria-label="t('wechatTestPrompt')" />
          <button
            type="button"
            class="button small primary"
            :disabled="!testText.trim() || sendingTest"
            @click="handleSendTest"
          >
            {{ t('wechatTestSend') }}
          </button>
        </span>
      </div>
    </div>

    <h3>{{ t('wechatUnknownSenders') }}</h3>
    <div class="settings-group">
      <div
        v-for="sender in unknownSenders"
        :key="sender.sender_id"
        class="wechat-sender-row"
      >
        <div class="wechat-sender-info">
          <strong class="mono">{{ sender.sender_id }}</strong>
          <span class="muted">{{ sender.count }} {{ t('count') }} · {{ new Date(sender.last_seen * 1000).toLocaleString('zh-CN') }}</span>
        </div>
        <span class="with-status">
          <button
            type="button"
            class="button small primary"
            @click="workbench.perform(() => bot.approveSender(sender.sender_id))"
          >
            {{ t('wechatApprove') }}
          </button>
        </span>
      </div>
      <div v-if="!unknownSenders.length" class="panel-empty compact">
        <Icon name="wechat" :size="20" /><span>{{ t('wechatEmptyUnknown') }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.wechat-section-title {
  display: flex;
  align-items: center;
  gap: 6px;
}
.wechat-brand-icon {
  color: #07c160;
}
.wechat-qr-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 18px;
  border-bottom: 1px solid var(--yz-border);
  background: var(--yz-subtle);
}
.wechat-qr-img {
  width: 200px;
  height: 200px;
  border-radius: 10px;
  background: #ffffff;
  padding: 8px;
  box-shadow: var(--yz-shadow-sm);
}
.wechat-qr-meta {
  display: flex;
  align-items: center;
  gap: 10px;
}
.wechat-owner-chips {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}
.owner-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.owner-remove {
  border: 0;
  background: transparent;
  color: inherit;
  padding: 0;
  display: inline-grid;
  place-items: center;
  cursor: pointer;
  opacity: 0.65;
}
.owner-remove:hover {
  opacity: 1;
}
.wechat-test-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  max-width: 420px;
}
.wechat-sender-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--yz-border);
}
.wechat-sender-row:last-child {
  border-bottom: 0;
}
.wechat-sender-info {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.wechat-sender-info .muted {
  font-size: 12px;
}
.panel-empty.compact {
  padding: 22px 12px;
}
</style>
