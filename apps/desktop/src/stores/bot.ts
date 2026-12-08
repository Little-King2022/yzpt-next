import { defineStore } from 'pinia'
import { computed, onScopeDispose, ref } from 'vue'
import type { components } from '../api/schema'
import { api, ensureOk, unwrap } from '../api/client'
import { t } from '../app/i18n'

export type BotOverview = components['schemas']['BotOverview']
export type BotSoulView = components['schemas']['BotSoulView']
export type BotSoulUpdate = components['schemas']['BotSoulUpdate']
export type BotConfigUpdate = components['schemas']['BotConfigUpdate']
export type BotScheduleView = components['schemas']['BotScheduleView']
export type BotScheduleCreate = components['schemas']['BotScheduleCreate']
export type BotScheduleUpdate = components['schemas']['BotScheduleUpdate']
export type BotDelegationView = components['schemas']['BotDelegationView']
export type BotNotificationView = components['schemas']['BotNotificationView']
export type ChannelHealthView = components['schemas']['ChannelHealthView']
export type WeChatStatus = components['schemas']['WeChatILinkStatus']
export type WeChatConfigUpdate = components['schemas']['WeChatILinkConfigUpdate']
export type WeChatQrStart = components['schemas']['WeChatQrStartView']
export type WeChatQrPoll = components['schemas']['WeChatQrStatusView']

export const useBot = defineStore('personal-bot', () => {
  const overview = ref<BotOverview | null>(null)
  const soul = ref<BotSoulView | null>(null)
  const schedules = ref<BotScheduleView[]>([])
  const delegations = ref<BotDelegationView[]>([])
  const notifications = ref<BotNotificationView[]>([])
  const wechat = ref<WeChatStatus | null>(null)
  const wechatProbeResult = ref<ChannelHealthView | null>(null)
  const qrSession = ref<{
    qrcode: string
    qrcode_image_data_url: string
    status: WeChatQrPoll['status']
    detail?: string | null
  } | null>(null)
  const loading = ref(false)
  let refreshTimer: ReturnType<typeof setTimeout> | undefined

  const botTitle = computed(() => overview.value?.config.bot_name || t('personalBot'))
  const unreadCount = computed(() => overview.value?.unread_count ?? 0)
  const wechatHealth = computed(() =>
    (overview.value?.channels ?? []).find((channel) => channel.channel_id === 'wechat_ilink'),
  )
  const wechatOnline = computed(() => !!wechatHealth.value?.connected)

  function syncTrayPreference(enabled?: boolean) {
    if (typeof enabled === 'boolean') void window.yzpt?.app.setCloseToTray?.(enabled)
  }

  async function refreshOverview() {
    const next = unwrap(await api().GET('/api/v1/bot/overview'))
    overview.value = next
    syncTrayPreference(next.config.close_to_tray)
    return next
  }

  function scheduleRefresh() {
    clearTimeout(refreshTimer)
    refreshTimer = setTimeout(() => {
      void refreshOverview().catch(() => undefined)
    }, 160)
  }

  async function loadSoul() {
    const next = unwrap(await api().GET('/api/v1/bot/soul'))
    soul.value = next
    syncTrayPreference(next.config.close_to_tray)
    return next
  }

  async function saveSoul(body: BotSoulUpdate) {
    const next = unwrap(await api().PUT('/api/v1/bot/soul', { body }))
    soul.value = next
    syncTrayPreference(next.config.close_to_tray)
    await refreshOverview()
    return next
  }

  async function saveConfig(config: BotConfigUpdate) {
    return saveSoul({ config })
  }

  async function resetSoul(target: 'soul' | 'heartbeat' | 'both' = 'both') {
    const next = unwrap(await api().POST('/api/v1/bot/soul:reset', { body: { target } }))
    soul.value = next
    await refreshOverview()
    return next
  }

  async function triggerHeartbeat() {
    await unwrap(await api().POST('/api/v1/bot/heartbeat:run'))
    scheduleRefresh()
  }

  async function loadSchedules(includeDisabled = true) {
    schedules.value = unwrap(
      await api().GET('/api/v1/bot/schedules', {
        params: { query: { include_disabled: includeDisabled } },
      }),
    )
    return schedules.value
  }

  async function createSchedule(body: BotScheduleCreate) {
    const created = unwrap(await api().POST('/api/v1/bot/schedules', { body }))
    await Promise.all([loadSchedules(), refreshOverview()])
    return created
  }

  async function updateSchedule(id: string, body: BotScheduleUpdate) {
    const updated = unwrap(
      await api().PATCH('/api/v1/bot/schedules/{schedule_id}', {
        params: { path: { schedule_id: id } },
        body,
      }),
    )
    await Promise.all([loadSchedules(), refreshOverview()])
    return updated
  }

  async function deleteSchedule(id: string) {
    ensureOk(
      await api().DELETE('/api/v1/bot/schedules/{schedule_id}', {
        params: { path: { schedule_id: id } },
      }),
    )
    schedules.value = schedules.value.filter((item) => item.id !== id)
    await refreshOverview()
  }

  async function runScheduleNow(id: string) {
    await unwrap(
      await api().POST('/api/v1/bot/schedules/{schedule_id}:run', {
        params: { path: { schedule_id: id } },
      }),
    )
    scheduleRefresh()
  }

  const delegationRequests = new Map<number, Promise<BotDelegationView[]>>()
  let delegationRevision = 0
  function loadDelegations(limit = 30, fresh = false): Promise<BotDelegationView[]> {
    const pending = delegationRequests.get(limit)
    if (pending && !fresh) return pending
    const revision = ++delegationRevision
    const request = (async () => {
      const next = unwrap(
        await api().GET('/api/v1/bot/delegations', { params: { query: { limit } } }),
      )
      if (revision === delegationRevision) delegations.value = next
      return next
    })().finally(() => {
      if (delegationRequests.get(limit) === request) delegationRequests.delete(limit)
    })
    delegationRequests.set(limit, request)
    return request
  }

  const delegationPollers = new Set<symbol>()
  let delegationTimer: ReturnType<typeof setInterval> | undefined
  /** All visible progress cards share one refresh; the last card releases the timer. */
  function watchDelegations() {
    const subscriber = Symbol()
    delegationPollers.add(subscriber)
    delegationTimer ??= setInterval(() => void loadDelegations().catch(() => undefined), 2000)
    return () => {
      delegationPollers.delete(subscriber)
      if (!delegationPollers.size) {
        clearInterval(delegationTimer)
        delegationTimer = undefined
      }
    }
  }
  onScopeDispose(() => {
    clearTimeout(refreshTimer)
    clearInterval(delegationTimer)
    delegationPollers.clear()
  })

  async function cancelDelegation(id: string) {
    const updated = unwrap(
      await api().POST('/api/v1/bot/delegations/{delegation_id}:cancel', {
        params: { path: { delegation_id: id } },
      }),
    )
    await Promise.all([loadDelegations(30, true), refreshOverview()])
    return updated
  }

  async function showConversation() {
    const [{ useWorkbenchMode }, { useAgent }, { useAgentic }] = await Promise.all([
      import('./mode'), import('./agent'), import('../agentic/workspace'),
    ])
    const mode = useWorkbenchMode(), agent = useAgent()
    mode.change('agentic')
    mode.modelopsOpen = false
    mode.libraryOpen = false
    mode.narrowTab = 'conversation'
    useAgentic().panelMaximized = false
    await agent.leaveWorkshop()
    await agent.openBot()
  }

  async function openDelegation(item: BotDelegationView) {
    const [{ useWorkbench }, { useWorkbenchMode }, { useAgent }, { useRuns }, { modelopsScope }] =
      await Promise.all([
        import('./workbench'),
        import('./mode'),
        import('./agent'),
        import('./runs'),
        import('../api/client'),
      ])
    const workbench = useWorkbench()
    const mode = useWorkbenchMode()
    const agent = useAgent()
    const runState = useRuns()

    mode.change('agentic')
    mode.libraryOpen = false

    if (item.target_kind === 'modelops') {
      const { useModelops } = await import('./modelops')
      const modelops = useModelops()
      mode.modelopsOpen = true
      modelopsScope.sessions.add(item.conversation_id)
      if (item.task_id) {
        modelops.selectedTaskId = item.task_id
        if (modelops.loaded) await modelops.select(item.task_id)
        await agent.enterWorkshop(item.task_id)
      }
      await runState.start()
      await agent.openConversation(item.conversation_id)
      return
    }

    mode.modelopsOpen = false
    await agent.leaveWorkshop()
    if (item.project_path && workbench.workspace.path !== item.project_path) {
      await workbench.openRecentWorkspace(item.project_path)
    }
    await runState.start()
    await agent.openConversation(item.conversation_id)
  }

  async function loadNotifications(unreadOnly = false) {
    notifications.value = unwrap(
      await api().GET('/api/v1/bot/notifications', {
        params: { query: { unread_only: unreadOnly, limit: 50 } },
      }),
    )
    return notifications.value
  }

  async function markAllRead() {
    if (!unreadCount.value) return
    await unwrap(
      await api().POST('/api/v1/bot/notifications:read', {
        body: { notification_ids: null },
      }),
    )
    if (overview.value) overview.value = { ...overview.value, unread_count: 0 }
    notifications.value = notifications.value.map((item) => ({ ...item, read: true }))
  }

  async function loadWechat() {
    wechat.value = unwrap(await api().GET('/api/v1/bot/channels/wechat'))
    return wechat.value
  }

  async function probeWechat() {
    wechatProbeResult.value = unwrap(
      await api().GET('/api/v1/bot/channels/wechat/health', {
        params: { query: { offline: false } },
      }),
    )
    await Promise.all([loadWechat(), refreshOverview()])
    return wechatProbeResult.value
  }

  async function patchWechat(body: WeChatConfigUpdate) {
    wechat.value = unwrap(await api().PATCH('/api/v1/bot/channels/wechat', { body }))
    await refreshOverview()
    return wechat.value
  }

  async function startWechatQr(): Promise<WeChatQrStart> {
    const started = unwrap(await api().POST('/api/v1/bot/channels/wechat/qr'))
    qrSession.value = {
      qrcode: started.qrcode,
      qrcode_image_data_url: started.qrcode_image_data_url,
      status: 'wait',
      detail: null,
    }
    return started
  }

  async function pollWechatQr(qrcode: string): Promise<WeChatQrPoll> {
    const result = unwrap(
      await api().GET('/api/v1/bot/channels/wechat/qr/{qrcode}', {
        params: { path: { qrcode } },
      }),
    )
    if (qrSession.value?.qrcode === qrcode) {
      qrSession.value = {
        ...qrSession.value,
        status: result.status,
        detail: result.detail ?? null,
      }
      if (result.status === 'confirmed') {
        qrSession.value = null
        await Promise.all([loadWechat(), refreshOverview()])
      }
    }
    return result
  }

  async function logoutWechat() {
    qrSession.value = null
    wechat.value = unwrap(await api().POST('/api/v1/bot/channels/wechat/logout'))
    await refreshOverview()
    return wechat.value
  }

  async function openWechatBind(seconds = 600) {
    wechat.value = unwrap(
      await api().POST('/api/v1/bot/channels/wechat/bind', {
        params: { query: { seconds } },
      }),
    )
    return wechat.value
  }

  async function sendWechatTest(text: string) {
    return unwrap(
      await api().POST('/api/v1/bot/channels/wechat:test', { body: { text } }),
    )
  }

  async function approveSender(senderId: string) {
    wechat.value = unwrap(
      await api().POST('/api/v1/bot/channels/wechat/senders:approve', {
        body: { sender_id: senderId },
      }),
    )
    await refreshOverview()
    return wechat.value
  }

  async function removeOwner(senderId: string) {
    wechat.value = unwrap(
      await api().POST('/api/v1/bot/channels/wechat/owners:remove', {
        body: { sender_id: senderId },
      }),
    )
    await refreshOverview()
    return wechat.value
  }

  async function loadAll() {
    loading.value = true
    try {
      await Promise.all([
        refreshOverview(),
        loadSoul(),
        loadSchedules(),
        loadDelegations(),
        loadWechat(),
      ])
    } finally {
      loading.value = false
    }
  }

  return {
    overview,
    soul,
    schedules,
    delegations,
    notifications,
    wechat,
    wechatProbeResult,
    qrSession,
    loading,
    botTitle,
    unreadCount,
    wechatHealth,
    wechatOnline,
    refreshOverview,
    scheduleRefresh,
    loadSoul,
    saveSoul,
    saveConfig,
    resetSoul,
    triggerHeartbeat,
    loadSchedules,
    createSchedule,
    updateSchedule,
    deleteSchedule,
    runScheduleNow,
    loadDelegations,
    watchDelegations,
    cancelDelegation,
    openDelegation,
    showConversation,
    loadNotifications,
    markAllRead,
    loadWechat,
    probeWechat,
    patchWechat,
    startWechatQr,
    pollWechatQr,
    logoutWechat,
    openWechatBind,
    sendWechatTest,
    approveSender,
    removeOwner,
    loadAll,
  }
})
