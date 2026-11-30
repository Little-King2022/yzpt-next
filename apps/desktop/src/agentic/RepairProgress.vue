<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from 'vue'
import { t, type TextKey } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { useWorkbench } from '../stores/workbench'
import {
  REPAIR_STEPS, repairActive, repairFailed, useRepairs, type RepairPhase, type RepairStep,
} from '../stores/repairs'
import { formatDuration, useNow } from './time'

const props = defineProps<{ repairId: string }>()
const repairs = useRepairs()
const workbench = useWorkbench()
const now = useNow()

const STEP_LABELS: Record<RepairStep, TextKey> = {
  waiting: 'repairStepWaiting',
  applying: 'repairStepApplying',
  verifying: 'repairStepVerifying',
  restarting: 'repairStepRestarting',
}
const STATE_LABELS: Record<RepairPhase, TextKey> = {
  waiting: 'codeRepairQueued',
  applying: 'codeRepairApplying',
  verifying: 'codeRepairVerifying',
  restarting: 'codeRepairRestarting',
  applied: 'codeRepairApplied',
  rolled_back: 'codeRepairRolledBack',
  rejected: 'codeRepairRejected',
  rollback_failed: 'codeRepairRollbackFailed',
}
const WAIT_LABELS: Record<string, TextKey> = {
  repair_origin_running: 'repairWaitOrigin',
  agent_running: 'repairWaitAgent',
  jobs_running: 'repairWaitJobs',
}
const CHECK_LABELS: Record<string, TextKey> = {
  'Targeted tests': 'repairCheckTests',
  'Desktop typecheck': 'repairCheckTypecheck',
}

const progress = computed(() => repairs.live[props.repairId])
const record = computed(() => repairs.records[props.repairId])
const phase = computed(() => repairs.phase(props.repairId))
const active = computed(() => repairActive(phase.value))
const failed = computed(() => repairFailed(phase.value))
const failedStep = computed(() => repairs.failedStep(props.repairId))
const message = computed(() => (failed.value || phase.value === 'applied')
  ? (progress.value?.message || record.value?.message || '') : '')
const restartApp = computed(() => phase.value === 'applied' && record.value?.restartScope === 'application')

function stepState(step: RepairStep) {
  const index = REPAIR_STEPS.indexOf(step)
  if (phase.value === 'applied') return 'done'
  if (failed.value) {
    const at = REPAIR_STEPS.indexOf(failedStep.value ?? 'waiting')
    return index < at ? 'done' : index === at ? 'failed' : 'pending'
  }
  const current = REPAIR_STEPS.indexOf(phase.value as RepairStep)
  return index < current ? 'done' : index === current ? 'current' : 'pending'
}

const hint = computed(() => {
  const live = progress.value
  if (!live || !active.value) return ''
  if (live.phase === 'waiting')
    return live.waitingFor ? t(WAIT_LABELS[live.waitingFor] ?? 'repairWaitBusy') : ''
  if (live.phase === 'verifying' && live.checks?.length)
    return live.checks.map((check) => (CHECK_LABELS[check] ? t(CHECK_LABELS[check]) : check)).join(' · ')
  return ''
})
const elapsed = computed(() =>
  progress.value && active.value ? formatDuration(now.value - progress.value.startedAt) : '')

let timer: ReturnType<typeof setInterval> | undefined
function stopPolling() {
  if (timer) clearInterval(timer)
  timer = undefined
}
// Without live IPC progress (another window, or a reload before the supervisor reported), the
// journal is the only source; poll it while the repair can still change.
watch(
  [() => props.repairId, () => workbench.connected, () => !progress.value && (!record.value || active.value)],
  ([id, connected, poll]) => {
    stopPolling()
    if (!connected) return
    void repairs.refresh(id).catch(() => undefined)
    if (poll) timer = setInterval(() => void repairs.refresh(id).catch(() => undefined), 3000)
  },
  { immediate: true },
)
onBeforeUnmount(stopPolling)
</script>

<template>
  <section v-if="phase" class="repair-progress" :class="{ active, failed, done: phase === 'applied' }"
    :aria-label="t('repairProgress')" :aria-busy="active">
    <header class="repair-head">
      <span v-if="active" class="spinner small" />
      <Icon v-else :name="failed ? 'error_circle' : 'checkmark_circle'" :size="15" />
      <strong>{{ t('repairProgress') }}</strong>
      <span class="repair-state" role="status">{{ t(STATE_LABELS[phase]) }}</span>
      <span v-if="restartApp" class="repair-state warn">{{ t('repairRestartApp') }}</span>
      <span class="repair-spacer" />
      <time v-if="elapsed" class="repair-time">{{ elapsed }}</time>
      <button v-if="phase === 'waiting' && progress" type="button" class="link-button"
        @click="repairs.cancel(repairId)">{{ t('repairCancel') }}</button>
    </header>
    <ol class="repair-steps">
      <li v-for="step in REPAIR_STEPS" :key="step" :class="stepState(step)">
        <span class="repair-dot" />
        <span>{{ t(STEP_LABELS[step]) }}</span>
        <span v-if="stepState(step) === 'current' && hint" class="repair-hint">{{ hint }}</span>
      </li>
    </ol>
    <details v-if="message" class="repair-message">
      <summary>{{ t('repairDetails') }}</summary>
      <pre>{{ message }}</pre>
    </details>
  </section>
</template>

<style scoped>
.repair-progress {
  margin: 8px 0;
  padding: 7px 10px 8px;
  border: 1px solid var(--yz-border);
  border-radius: 9px;
  background: var(--yz-panel);
  font-size: 12px;
}
.repair-progress.failed { border-color: color-mix(in srgb, var(--yz-danger) 45%, var(--yz-border)); }
.repair-head {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 7px;
  color: var(--yz-text);
}
.repair-progress.done .repair-head :deep(svg) { color: var(--yz-accent); }
.repair-progress.failed .repair-head :deep(svg) { color: var(--yz-danger); }
.repair-state { color: var(--yz-muted); font-size: 11px; }
.repair-state.warn { color: var(--yz-danger); }
.repair-spacer { flex: 1; }
.repair-time { color: var(--yz-muted); font-size: 11px; font-variant-numeric: tabular-nums; }
.repair-steps {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin: 7px 0 0;
  padding: 0;
  list-style: none;
  color: var(--yz-muted);
}
.repair-steps li { display: flex; align-items: center; gap: 5px; }
.repair-dot {
  width: 7px;
  height: 7px;
  border: 1px solid var(--yz-muted);
  border-radius: 50%;
}
.repair-steps li.done { color: var(--yz-text); }
.repair-steps li.done .repair-dot { border-color: var(--yz-accent); background: var(--yz-accent); }
.repair-steps li.current { color: var(--yz-text); font-weight: 600; }
.repair-steps li.current .repair-dot {
  border-color: var(--yz-accent);
  animation: repair-pulse 1.2s ease-in-out infinite;
}
.repair-steps li.failed { color: var(--yz-danger); }
.repair-steps li.failed .repair-dot { border-color: var(--yz-danger); background: var(--yz-danger); }
.repair-hint { color: var(--yz-muted); font-weight: 400; }
.repair-message { margin-top: 6px; }
.repair-message summary { color: var(--yz-muted); cursor: pointer; }
.repair-message pre {
  max-height: 220px;
  margin: 4px 0 0;
  overflow: auto;
  color: var(--yz-text);
  font-family: Consolas, 'Cascadia Mono', monospace;
  font-size: 11px;
  white-space: pre-wrap;
}
@keyframes repair-pulse {
  50% { background: color-mix(in srgb, var(--yz-accent) 50%, transparent); }
}
</style>
