<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { confirmAction } from '../app/confirm'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import YSwitch from '../ui/YSwitch.vue'
import YSelect from '../ui/YSelect.vue'
import YNumber from '../ui/YNumber.vue'
import YSegmented from '../ui/YSegmented.vue'
import YDialog from '../ui/YDialog.vue'
import { useWorkbench } from '../stores/workbench'
import {
  useBot,
  type BotConfigUpdate,
  type BotScheduleCreate,
  type BotScheduleView,
} from '../stores/bot'

const CodeEditor = defineAsyncComponent(() => import('../agentic/CodeEditor.vue'))
const emit = defineEmits<{ dirtyChange: [dirty: boolean]; savingChange: [saving: boolean] }>()
const workbench = useWorkbench()
const bot = useBot()

const activeDoc = ref<'soul' | 'heartbeat'>('soul')
const soulDraft = ref('')
const heartbeatDraft = ref('')
const botName = ref('')
const proactiveEnabled = ref(true)
const heartbeatEnabled = ref(false)
const heartbeatMinutes = ref(30)
const quietStart = ref('23:00')
const quietEnd = ref('08:00')
const notifyDesktop = ref<'exceptions_only' | 'all'>('exceptions_only')
const closeToTray = ref(true)
const savingDoc = ref(false)
const loadingDoc = ref(false)
const docLoadFailed = ref(false)
const docBaseline = ref<{ soul: string; heartbeat: string } | null>(null)
watch(savingDoc, (value) => emit('savingChange', value), { flush: 'sync' })

function syncFromSoul() {
  if (!bot.soul) return
  soulDraft.value = bot.soul.soul
  heartbeatDraft.value = bot.soul.heartbeat
  docBaseline.value = { soul: bot.soul.soul, heartbeat: bot.soul.heartbeat }
  botName.value = bot.soul.config.bot_name
  proactiveEnabled.value = bot.soul.config.proactive_enabled
  heartbeatEnabled.value = bot.soul.config.heartbeat_enabled
  heartbeatMinutes.value = bot.soul.config.heartbeat_interval_minutes
  quietStart.value = bot.soul.config.quiet_hours_start || ''
  quietEnd.value = bot.soul.config.quiet_hours_end || ''
  notifyDesktop.value = bot.soul.config.notify_desktop_tasks
  closeToTray.value = bot.soul.config.close_to_tray
}

async function loadSoul() {
  if (loadingDoc.value) return
  loadingDoc.value = true
  docLoadFailed.value = false
  const loaded = await workbench.perform(async () => {
    await bot.loadSoul()
    if (!docDirty.value) syncFromSoul()
    return true
  })
  loadingDoc.value = false
  docLoadFailed.value = !loaded
}
onMounted(() => {
  void loadSoul()
  void workbench.perform(() => Promise.all([bot.loadSchedules(), bot.refreshOverview()]))
})

watch(
  () => [bot.soul?.soul_updated_at, bot.soul?.heartbeat_updated_at] as const,
  () => {
    if (!docDirty.value) syncFromSoul()
  },
)

const docDirty = computed(() => {
  if (!docBaseline.value) return false
  return soulDraft.value !== docBaseline.value.soul || heartbeatDraft.value !== docBaseline.value.heartbeat
})
syncFromSoul()
watch(docDirty, (value) => emit('dirtyChange', value), { immediate: true })
onBeforeUnmount(() => {
  emit('dirtyChange', false)
  emit('savingChange', false)
})

const currentDoc = computed({
  get: () => (activeDoc.value === 'soul' ? soulDraft.value : heartbeatDraft.value),
  set: (val: string) => {
    if (activeDoc.value === 'soul') soulDraft.value = val
    else heartbeatDraft.value = val
  },
})

const docTabs = computed(() => [
  { value: 'soul', label: t('botSoulFile') },
  { value: 'heartbeat', label: t('botHeartbeatFile') },
])

const notifyOptions = computed(() => [
  { value: 'exceptions_only' as const, label: t('botNotifyExceptions') },
  { value: 'all' as const, label: t('botNotifyAll') },
])

async function saveConfigPatch(patch: BotConfigUpdate) {
  await workbench.perform(async () => {
    await bot.saveConfig(patch)
    if (!docDirty.value) syncFromSoul()
  })
}

async function saveMarkdown() {
  if (!docDirty.value || savingDoc.value || loadingDoc.value) return
  savingDoc.value = true
  try {
    await workbench.perform(async () => {
      await bot.saveSoul({
        soul: soulDraft.value,
        heartbeat: heartbeatDraft.value,
      })
      syncFromSoul()
      ElMessage.success(t('botSoulSaved'))
    })
  } finally {
    savingDoc.value = false
  }
}

async function restoreDefaultSoul() {
  if (savingDoc.value || loadingDoc.value || !docBaseline.value) return
  try {
    await confirmAction(t('botResetSoulConfirm'), '', {
      confirmButtonText: t('reset'),
      cancelButtonText: t('cancel'),
      type: 'warning',
    })
  } catch {
    return
  }
  if (savingDoc.value) return
  savingDoc.value = true
  try {
    await workbench.perform(async () => {
      await bot.resetSoul('both')
      syncFromSoul()
      ElMessage.success(t('botSoulSaved'))
    })
  } finally {
    savingDoc.value = false
  }
}

async function runHeartbeatNow() {
  await workbench.perform(async () => {
    await bot.triggerHeartbeat()
    ElMessage.success(t('botHeartbeatTriggered'))
  })
}

const creatingSchedule = ref(false)
const schedTitle = ref('')
const schedPrompt = ref('')
const schedKind = ref<'once' | 'interval' | 'cron'>('interval')
const schedDelayMinutes = ref<number>(30)
const schedEveryMinutes = ref<number>(60)
const schedCron = ref('0 9 * * 1-5')
const schedPushWechat = ref(true)

const scheduleKinds = computed(() => [
  { value: 'once', label: t('botScheduleOnce') },
  { value: 'interval', label: t('botScheduleInterval') },
  { value: 'cron', label: t('botScheduleCron') },
])

const kindLabels: Record<BotScheduleView['kind'], TextKey> = {
  once: 'botScheduleOnce',
  interval: 'botScheduleInterval',
  cron: 'botScheduleCron',
}

function scheduleSpec(item: BotScheduleView) {
  if (item.kind === 'cron') return item.cron_expr || ''
  if (item.kind === 'interval') return `${item.every_minutes ?? 0} ${t('botMinutes')}`
  return item.run_at ? new Date(item.run_at).toLocaleString('zh-CN') : ''
}

const formatTime = (iso?: string | null) =>
  iso
    ? new Date(iso).toLocaleString('zh-CN', {
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
      })
    : '—'

async function submitSchedule() {
  if (!schedTitle.value.trim() || !schedPrompt.value.trim()) return
  const body: BotScheduleCreate = {
    title: schedTitle.value.trim(),
    prompt: schedPrompt.value.trim(),
    kind: schedKind.value,
    enabled: true,
    push_wechat: schedPushWechat.value,
    ...(schedKind.value === 'once' ? { delay_minutes: schedDelayMinutes.value || 30 } : {}),
    ...(schedKind.value === 'interval' ? { every_minutes: schedEveryMinutes.value || 60 } : {}),
    ...(schedKind.value === 'cron' ? { cron_expr: schedCron.value.trim() } : {}),
  }
  await workbench.perform(async () => {
    await bot.createSchedule(body)
    creatingSchedule.value = false
    schedTitle.value = ''
    schedPrompt.value = ''
  })
}
</script>

<template>
  <div class="settings-form bot-settings">
    <h3>{{ t('personalBot') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('botName') }}</span>
        <el-input
          v-model="botName"
          class="control"
          maxlength="40"
          :placeholder="t('personalBot')"
          :aria-label="t('botName')"
          @change="saveConfigPatch({ bot_name: botName.trim() || t('personalBot') })"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('botProactiveEnabled') }}</span>
        <YSwitch
          v-model="proactiveEnabled"
          :aria-label="t('botProactiveEnabled')"
          @update:model-value="saveConfigPatch({ proactive_enabled: $event })"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('botNotifyDesktop') }}</span>
        <YSelect
          v-model="notifyDesktop"
          :options="notifyOptions"
          :aria-label="t('botNotifyDesktop')"
          width="180px"
          @update:model-value="saveConfigPatch({ notify_desktop_tasks: $event })"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('botCloseToTray') }}</span>
        <YSwitch
          v-model="closeToTray"
          :aria-label="t('botCloseToTray')"
          @update:model-value="saveConfigPatch({ close_to_tray: $event })"
        />
      </div>
    </div>

    <h3>{{ t('botHeartbeat') }}</h3>
    <div class="settings-group">
      <div class="settings-row">
        <span>{{ t('botHeartbeat') }}</span>
        <span class="with-status">
          <span v-if="bot.overview?.heartbeat.last_checked_at" class="status-pill">
            {{ formatTime(bot.overview.heartbeat.last_checked_at) }}
          </span>
          <button
            type="button"
            class="button small"
            data-testid="bot-heartbeat-now"
            @click="runHeartbeatNow"
          >
            <Icon name="flash" :size="14" />{{ t('botHeartbeatNow') }}
          </button>
          <YSwitch
            v-model="heartbeatEnabled"
            :aria-label="t('botHeartbeat')"
            @update:model-value="saveConfigPatch({ heartbeat_enabled: $event })"
          />
        </span>
      </div>
      <div class="settings-row">
        <span>{{ t('botHeartbeatInterval') }}</span>
        <YNumber
          v-model="heartbeatMinutes"
          :min="5"
          :max="1440"
          :step="5"
          :unit="t('botMinutes')"
          :aria-label="t('botHeartbeatInterval')"
          width="140px"
          @change="saveConfigPatch({ heartbeat_interval_minutes: heartbeatMinutes })"
        />
      </div>
      <div class="settings-row">
        <span>{{ t('botQuietHours') }}</span>
        <span class="bot-quiet-range">
          <input
            v-model="quietStart"
            type="time"
            class="bot-time-input"
            :aria-label="t('botQuietHours')"
            @change="saveConfigPatch({ quiet_hours_start: quietStart || '' })"
          />
          <span class="muted">–</span>
          <input
            v-model="quietEnd"
            type="time"
            class="bot-time-input"
            :aria-label="t('botQuietHours')"
            @change="saveConfigPatch({ quiet_hours_end: quietEnd || '' })"
          />
        </span>
      </div>
    </div>

    <div class="bot-section-head">
      <h3>{{ t('botSoul') }}</h3>
      <span class="bot-section-actions">
        <YSegmented v-model="activeDoc" :options="docTabs" :aria-label="t('botSoul')" />
        <button type="button" class="button small" :disabled="!docBaseline || savingDoc || loadingDoc" @click="restoreDefaultSoul">
          <Icon name="arrow_reset" :size="14" />{{ t('botResetSoul') }}
        </button>
        <button
          type="button"
          class="button small primary"
          :disabled="!docDirty || savingDoc || loadingDoc"
          data-testid="bot-soul-save"
          @click="saveMarkdown"
        >
          <Icon name="save" :size="14" />{{ t('save') }}
        </button>
      </span>
    </div>
    <CodeEditor
      v-if="docBaseline"
      v-model="currentDoc"
      language="markdown"
      :read-only="savingDoc || loadingDoc"
      :label="activeDoc === 'soul' ? t('botSoulFile') : t('botHeartbeatFile')"
      allow-save-shortcut
      @save="saveMarkdown"
    />
    <div v-else class="panel-empty" role="status" :aria-label="t('botSoul')">
      <template v-if="docLoadFailed">
        <Icon name="warning" :size="22" /><span>{{ t('failed') }}</span>
        <button type="button" class="button small" @click="loadSoul">{{ t('refresh') }}</button>
      </template>
      <span v-else class="spinner" />
    </div>

    <div class="bot-section-head">
      <h3>{{ t('botSchedules') }}</h3>
      <button
        type="button"
        class="button small primary"
        data-testid="bot-schedule-new"
        @click="creatingSchedule = true"
      >
        <Icon name="add" :size="14" />{{ t('botNewSchedule') }}
      </button>
    </div>
    <div class="settings-group">
      <div v-for="item in bot.schedules" :key="item.id" class="bot-schedule-row">
        <div class="bot-schedule-main">
          <strong>{{ item.title }}</strong>
          <span class="bot-schedule-tags">
            <span class="status-tag">{{ t(kindLabels[item.kind]) }}</span>
            <span class="mono muted">{{ scheduleSpec(item) }}</span>
            <span v-if="item.push_wechat" class="status-tag">{{ t('wechatChannel') }}</span>
            <span v-if="item.next_run_at" class="muted"
              >{{ t('botScheduleNext') }} {{ formatTime(item.next_run_at) }}</span
            >
          </span>
        </div>
        <span class="with-status">
          <button
            type="button"
            class="agent-icon-button small"
            :title="t('botScheduleRunNow')"
            :aria-label="t('botScheduleRunNow')"
            @click="workbench.perform(() => bot.runScheduleNow(item.id))"
          >
            <Icon name="play" :size="14" />
          </button>
          <YSwitch
            :model-value="item.enabled"
            :aria-label="item.title"
            @update:model-value="
              workbench.perform(() => bot.updateSchedule(item.id, { enabled: $event }))
            "
          />
          <button
            type="button"
            class="agent-icon-button small"
            :title="t('remove')"
            :aria-label="t('remove')"
            @click="workbench.perform(() => bot.deleteSchedule(item.id))"
          >
            <Icon name="delete" :size="14" />
          </button>
        </span>
      </div>
      <div v-if="!bot.schedules.length" class="panel-empty compact">
        <Icon name="calendar_ltr" :size="20" /><span>{{ t('botEmptySchedules') }}</span>
      </div>
    </div>

    <YDialog v-model:open="creatingSchedule" :title="t('botNewSchedule')" width="480px">
      <form class="y-dialog-body memory-create" @submit.prevent="submitSchedule">
        <label class="field-stack">
          <span>{{ t('name') }}</span>
          <el-input v-model="schedTitle" maxlength="120" :aria-label="t('name')" />
        </label>
        <div class="field-line">
          <span>{{ t('fieldType') }}</span>
          <YSegmented v-model="schedKind" :options="scheduleKinds" :aria-label="t('fieldType')" />
        </div>
        <div v-if="schedKind === 'once'" class="field-line">
          <span>{{ t('botScheduleEvery') }}</span>
          <YNumber
            v-model="schedDelayMinutes"
            :min="1"
            :max="525600"
            :step="5"
            :unit="t('botMinutes')"
            width="150px"
          />
        </div>
        <div v-else-if="schedKind === 'interval'" class="field-line">
          <span>{{ t('botScheduleEvery') }}</span>
          <YNumber
            v-model="schedEveryMinutes"
            :min="1"
            :max="43200"
            :step="10"
            :unit="t('botMinutes')"
            width="150px"
          />
        </div>
        <label v-else class="field-stack">
          <span>{{ t('botScheduleCronExpr') }}</span>
          <el-input
            v-model="schedCron"
            placeholder="0 9 * * 1-5"
            :aria-label="t('botScheduleCronExpr')"
          />
        </label>
        <div class="field-line">
          <span>{{ t('botSchedulePushWechat') }}</span>
          <YSwitch v-model="schedPushWechat" :aria-label="t('botSchedulePushWechat')" />
        </div>
        <label class="field-stack">
          <span>{{ t('agentPrompt') }}</span>
          <el-input
            v-model="schedPrompt"
            type="textarea"
            :rows="4"
            maxlength="4000"
            :aria-label="t('agentPrompt')"
          />
        </label>
        <button type="submit" hidden />
      </form>
      <template #footer>
        <button class="button" type="button" @click="creatingSchedule = false">
          {{ t('cancel') }}
        </button>
        <button
          class="button primary"
          type="button"
          :disabled="!schedTitle.trim() || !schedPrompt.trim()"
          @click="submitSchedule"
        >
          {{ t('create') }}
        </button>
      </template>
    </YDialog>
  </div>
</template>

<style scoped>
.bot-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 22px 0 8px;
}
.bot-section-head h3 {
  margin: 0;
}
.bot-section-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.bot-quiet-range {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.bot-time-input {
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  background: var(--yz-panel);
  color: var(--yz-text);
  font: inherit;
  font-variant-numeric: tabular-nums;
  padding: 4px 8px;
}
.bot-schedule-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--yz-border);
}
.bot-schedule-row:last-child {
  border-bottom: 0;
}
.bot-schedule-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.bot-schedule-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
}
.panel-empty.compact {
  padding: 24px 12px;
}
</style>
