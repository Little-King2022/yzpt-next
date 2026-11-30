<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import Icon from '../app/Icon.vue'
import { t, type TextKey } from '../app/i18n'
import { motionIsReduced, onMotionChange } from '../app/motion'
import { useBackendRestart } from '../stores/backendRestart'
import { repairFailed, useRepairs, type RepairStep } from '../stores/repairs'
import { useWorkbench } from '../stores/workbench'
import { createRestartField, type FieldMode } from './restartField'
import './backend-restart.css'

type Step = 'applying' | 'verifying' | 'restarting' | 'restoring'
const STEPS: Step[] = ['applying', 'verifying', 'restarting', 'restoring']
const STEP_LABELS: Record<Step, TextKey> = {
  applying: 'repairStepApplying',
  verifying: 'repairStepVerifying',
  restarting: 'repairStepRestarting',
  restoring: 'restartStepRestore',
}
const CHECK_LABELS: Record<string, TextKey> = {
  'Targeted tests': 'repairCheckTests',
  'Desktop typecheck': 'repairCheckTypecheck',
}

const restart = useBackendRestart(),
  repairs = useRepairs(),
  workbench = useWorkbench()
const panel = ref<HTMLElement>(),
  canvas = ref<HTMLCanvasElement>()

const live = computed(() => (restart.signal ? repairs.live[restart.signal.id] : undefined))
const supervising = computed(() => restart.stage === 'down')
/** Index of the step in progress; the last observed one when the restart stops. */
const stepIndex = (step: RepairStep | undefined) =>
  step === 'restarting' ? 2 : step === 'verifying' ? 1 : 0
const progressIndex = computed(() => {
  if (restart.stage === 'reconnecting' || restart.stage === 'restoring') return 3
  const phase = live.value?.phase
  if (phase === 'applied') return 3
  if (phase === 'verifying' || phase === 'restarting') return stepIndex(phase)
  if (phase && repairFailed(phase)) return stepIndex(repairs.failedStep(restart.signal?.id ?? ''))
  return 0
})
const stoppedAt = ref(0)
watch(
  () => restart.stage,
  (stage, previous) => {
    if (stage === 'result') {
      stoppedAt.value = stepIndex(repairs.failedStep(restart.signal?.id ?? ''))
    } else if (stage === 'failed' && previous !== 'failed') {
      stoppedAt.value = restart.failure === 'backend' ? Math.min(progressIndex.value, 2) : progressIndex.value
    }
  },
)
function stepState(index: number) {
  const stopped = restart.stage === 'result' || restart.stage === 'failed'
  const current = stopped ? stoppedAt.value : progressIndex.value
  if (index < current) return 'done'
  if (index > current) return 'pending'
  return stopped ? 'stopped' : 'current'
}
const checks = computed(() =>
  supervising.value && live.value?.phase === 'verifying'
    ? (live.value.checks ?? []).map((check) => (CHECK_LABELS[check] ? t(CHECK_LABELS[check]) : check))
    : [],
)

const title = computed(() => {
  if (restart.stage === 'failed') return t('restartFailed')
  if (restart.stage === 'result')
    return t(restart.outcome === 'rejected' ? 'restartRejected' : 'restartRolledBack')
  if (restart.stage === 'reconnecting' || restart.stage === 'restoring') return t('restartRestoring')
  return t('restartApplying')
})
const failureText = computed(() => {
  if (restart.failure === 'timeout') return t('restartTimeout')
  if (restart.failure === 'reconnect') return restart.failureMessage || t('restartReconnectFailed')
  if (restart.failure === 'backend') return t('codeRepairRollbackFailed')
  return ''
})
const details = computed(() => {
  if (restart.stage === 'failed' && restart.failure === 'backend') return restart.failureMessage
  if (restart.stage === 'result') return restart.signal?.message ?? ''
  return ''
})
const tone = computed(() =>
  restart.stage === 'failed' ? 'alert' : restart.stage === 'result' ? 'rest' : 'busy')

// Elapsed time ticks only while the overlay is shown and freezes on a result.
const now = ref(Date.now())
let clock: ReturnType<typeof setInterval> | undefined
watch(
  () => restart.covering && tone.value === 'busy',
  (running) => {
    clearInterval(clock)
    clock = undefined
    now.value = Date.now()
    if (running) clock = setInterval(() => (now.value = Date.now()), 1000)
  },
  { immediate: true },
)
const elapsed = computed(() => {
  const seconds = Math.max(0, Math.floor((now.value - restart.startedAt) / 1000))
  const two = (value: number) => String(value).padStart(2, '0')
  const hours = Math.floor(seconds / 3600)
  const minutes = two(Math.floor((seconds % 3600) / 60))
  return hours ? `${hours}:${minutes}:${two(seconds % 60)}` : `${minutes}:${two(seconds % 60)}`
})

// The field follows the restart: survey while supervised, quicken and fill once restored.
const fieldMode = computed<FieldMode>(() => {
  if (restart.stage === 'failed') return 'alert'
  if (restart.stage === 'result') return 'rest'
  if (restart.stage === 'restoring') return 'gather'
  return 'scan'
})
let field: ReturnType<typeof createRestartField> | undefined
watch(canvas, (element) => {
  field?.destroy()
  field = element ? createRestartField(element, motionIsReduced) : undefined
  field?.setMode(fieldMode.value)
})
watch(fieldMode, (mode) => field?.setMode(mode))
const stopMotion = onMotionChange(() => field?.refresh())
const themeObserver = new MutationObserver(() => field?.refresh())
themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })

// The workspace under the overlay keeps its state but takes no input until it is restored.
const inertElements = shallowRef<Element[]>([])
watch(
  () => restart.covering,
  async (covering) => {
    document.documentElement.toggleAttribute('data-backend-restart', covering)
    for (const element of inertElements.value) element.removeAttribute('inert')
    inertElements.value = []
    if (!covering) return
    const shell = document.querySelector('.app-shell')
    inertElements.value = [...(shell?.children ?? [])].filter(
      (element) => !element.classList.contains('backend-restart') && !element.hasAttribute('inert'),
    )
    for (const element of inertElements.value) element.setAttribute('inert', '')
    await nextTick()
    panel.value?.focus({ preventScroll: true })
  },
  { immediate: true, flush: 'post' },
)
function keydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && restart.stage === 'result') {
    event.preventDefault()
    restart.dismiss()
  }
}
onBeforeUnmount(() => {
  clearInterval(clock)
  field?.destroy()
  stopMotion()
  themeObserver.disconnect()
  document.documentElement.removeAttribute('data-backend-restart')
  for (const element of inertElements.value) element.removeAttribute('inert')
})
</script>

<template>
  <Transition name="backend-restart" appear :duration="{ enter: 560, leave: 720 }">
    <div
      v-if="restart.covering"
      class="backend-restart"
      :class="[`tone-${tone}`, `stage-${restart.stage}`]"
      data-testid="backend-restart"
      :data-stage="restart.stage"
    >
      <div class="restart-drag" aria-hidden="true" />
      <canvas ref="canvas" class="restart-field" aria-hidden="true" />
      <section
        ref="panel"
        class="restart-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="backend-restart-title"
        tabindex="-1"
        @keydown="keydown"
      >
        <header class="restart-head">
          <span class="restart-mark" aria-hidden="true">
            <Icon v-if="tone === 'alert'" name="warning" :size="18" />
            <Icon v-else-if="tone === 'rest'" name="arrow_undo" :size="18" />
            <Icon v-else name="plant_grass" :size="18" />
          </span>
          <div class="restart-heading">
            <h1 id="backend-restart-title" aria-live="polite">{{ title }}</h1>
            <p v-if="workbench.workspace.project?.name" class="restart-project">
              {{ workbench.workspace.project.name }}
            </p>
          </div>
          <time class="restart-clock" :aria-label="t('restartElapsed')">{{ elapsed }}</time>
        </header>
        <ol class="restart-steps" :aria-label="t('restartSteps')">
          <li v-for="(step, index) in STEPS" :key="step" :class="stepState(index)">
            <span class="restart-node" aria-hidden="true" />
            <span class="restart-step-label">{{ t(STEP_LABELS[step]) }}</span>
          </li>
        </ol>
        <TransitionGroup v-if="checks.length" tag="ul" name="restart-check" class="restart-checks">
          <li v-for="check in checks" :key="check">{{ check }}</li>
        </TransitionGroup>
        <p v-if="failureText" class="restart-failure" role="alert">{{ failureText }}</p>
        <details v-if="details" class="restart-details">
          <summary>{{ t('repairDetails') }}</summary>
          <pre>{{ details }}</pre>
        </details>
        <footer v-if="tone !== 'busy'" class="restart-actions">
          <template v-if="restart.stage === 'failed'">
            <button type="button" class="button" @click="restart.dismiss()">{{ t('close') }}</button>
            <button type="button" class="button primary" @click="restart.retry()">{{ t('restartRetry') }}</button>
          </template>
          <button v-else type="button" class="button primary" @click="restart.dismiss()">
            {{ t('restartReturn') }}
          </button>
        </footer>
      </section>
    </div>
  </Transition>
</template>
