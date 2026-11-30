import { t } from '../app/i18n'
import { motionIsReduced, setMotionPreference } from '../app/motion'
import { afterPaint, estimateLaunchProgress, loadingStages } from './launch'

const screen = document.getElementById('launch-screen')!
const heading = screen.querySelector('.launch-title')!
const project = screen.querySelector<HTMLElement>('.launch-project')!
const stage = screen.querySelector('.launch-phase')!
const progress = screen.querySelector('.launch-progress')!
const number = progress.querySelector('.launch-number')!
const startedAt = performance.now()
let shown = 0
let phaseText: string = t('workspaceConnecting')

heading.textContent = t('launchTitle')
stage.textContent = phaseText
progress.setAttribute('aria-label', t('launchProgressEstimate'))

function showProgress(value: number) {
  if (value <= shown) return
  const numeral = document.createElement('span')
  numeral.className = 'launch-number-change'
  numeral.textContent = String(value)
  number.replaceChildren(numeral)
  shown = value
  progress.setAttribute('aria-valuenow', String(value))
}

function showPhase(text: string) {
  if (text === phaseText) return
  const next = document.createElement('span')
  next.className = 'launch-phase-in'
  next.textContent = text
  stage.replaceChildren(next)
  if (!motionIsReduced()) {
    const previous = document.createElement('span')
    previous.className = 'launch-phase-out'
    previous.ariaHidden = 'true'
    previous.textContent = phaseText
    previous.addEventListener('animationend', () => previous.remove(), { once: true })
    previous.addEventListener('animationcancel', () => previous.remove(), { once: true })
    stage.append(previous)
  }
  phaseText = text
}

const timer = window.setInterval(() => {
  showProgress(estimateLaunchProgress(performance.now() - startedAt))
}, 250)

window.yzptLaunch?.listen(async (update) => {
  if (update === 'ready') {
    window.clearInterval(timer)
    screen.dataset.phase = 'ready'
    showPhase(t('ready'))
    showProgress(100)
    await Promise.allSettled(
      [progress, stage].flatMap((element) =>
        element.getAnimations({ subtree: true }).map((animation) => animation.finished),
      ),
    )
    await afterPaint()
    window.yzptLaunch?.painted()
    return
  }

  const { phase, name, motion } = update
  setMotionPreference(motion)
  screen.dataset.phase = phase
  if (project.textContent !== name) project.textContent = name
  project.hidden = !name
  showPhase(t(loadingStages[phase].label))
})
