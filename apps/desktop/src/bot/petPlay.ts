import { computed, onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'
import { motionIsReduced, onMotionChange } from '../app/motion'
import type { PetMotion } from './activity'

const gestureDuration = {
  wave: 1100, hop: 800, peek: 1650,
  doze: 3100, sneeze: 1500, hum: 2650, stretch: 2300, sprout: 1750, firefly: 2900,
} as const
type Gesture = keyof typeof gestureDuration
export const idleGestures = Object.keys(gestureDuration) as Gesture[]
type Play = Gesture | 'rest' | 'walk-right' | 'salute' | 'walk-left'

export function usePetPlay(sprite: Ref<HTMLElement | undefined>, props: {
  motion: PetMotion; rail?: boolean; dragging?: boolean
}) {
  const visible = ref(false), foreground = ref(!document.hidden), reduced = ref(motionIsReduced())
  const play = ref<Play>('rest'), gaze = ref<number | null>(null), greeting = ref(false)
  const available = computed(() => visible.value && foreground.value && !reduced.value &&
    !props.dragging && props.motion === 'idle')
  const walking = computed(() => ['walk-right', 'salute', 'walk-left'].includes(play.value))
  const pose = computed(() => {
    if (props.motion !== 'idle') return props.motion
    if (!available.value) return 'rest'
    if (walking.value || greeting.value) return play.value
    return gaze.value === null ? play.value : 'gaze'
  })
  let timer: ReturnType<typeof setTimeout> | undefined
  let firstWalk = true, lastGesture: Gesture | undefined
  let remaining: Gesture[] = []
  const gestureMs = computed(() => {
    const durations: Partial<Record<Play, number>> = gestureDuration
    return durations[play.value]
  })
  let observer: IntersectionObserver | undefined, stopMotion: (() => void) | undefined
  let pointer: { x: number; y: number } | undefined, frame = 0
  let bounce: Animation | undefined

  function later(action: () => void, ms: number) {
    clearTimeout(timer)
    timer = setTimeout(action, ms)
  }
  function queueIdle() {
    later(idleAction, props.rail && firstWalk ? 260 : 3200 + Math.random() * 4200)
  }
  function rest() {
    play.value = 'rest'
    greeting.value = false
    updateGaze()
    queueIdle()
  }
  function takeWalk() {
    play.value = 'walk-right'
  }
  function finishWalkLeg() {
    if (!available.value) return
    if (play.value === 'walk-right') {
      play.value = 'salute'
      later(() => { play.value = 'walk-left' }, gestureDuration.wave)
    } else if (play.value === 'walk-left') {
      firstWalk = false
      rest()
    }
  }
  function gesture(choices: Gesture[]) {
    const pool = choices.length > 1 ? choices.filter(item => item !== lastGesture) : choices
    const chosen = pool[Math.floor(Math.random() * pool.length)]
    lastGesture = chosen
    play.value = chosen
    later(rest, gestureDuration[chosen])
    return chosen
  }
  function idleAction() {
    if (!available.value) return
    if (props.rail && firstWalk) takeWalk()
    else if (gaze.value !== null) queueIdle()
    else if (props.rail && Math.random() < 0.35) takeWalk()
    else {
      if (!remaining.length) remaining = [...idleGestures]
      const chosen = gesture(remaining)
      remaining.splice(remaining.indexOf(chosen), 1)
    }
  }
  function greet() {
    if (reduced.value || props.dragging || !sprite.value) return
    bounce?.cancel()
    bounce = sprite.value.animate([{ scale: '1' }, { scale: '0.93 1.05' }, { scale: '1' }], { duration: 230 })
    if (!available.value || walking.value) return
    greeting.value = true
    gesture(['wave', 'hop'])
  }
  function updateGaze() {
    if (!pointer || !sprite.value || !available.value) {
      gaze.value = null
      return
    }
    const box = sprite.value.getBoundingClientRect()
    const dx = pointer.x - (box.left + box.width / 2)
    const dy = pointer.y - (box.top + box.height * 0.56)
    const distance = Math.hypot(dx, dy)
    // The last sixteen cells run clockwise from straight up, eight cells per row.
    gaze.value = distance < 5 || distance > Math.max(110, box.width * 2.25) ? null
      : (Math.round(Math.atan2(dx, -dy) * 8 / Math.PI) + 16) % 16
  }
  function movePointer(event: PointerEvent) {
    if (event.pointerType === 'touch') return
    pointer = { x: event.clientX, y: event.clientY }
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; updateGaze() })
  }
  function clearPointer() {
    pointer = undefined
    gaze.value = null
  }
  function leaveWindow(event: PointerEvent) {
    if (!event.relatedTarget) clearPointer()
  }
  function visibilityChanged() { foreground.value = !document.hidden }

  watch(available, (enabled, _, cleanup) => {
    if (!enabled) return
    queueIdle()
    window.addEventListener('pointermove', movePointer, { passive: true })
    window.addEventListener('pointerout', leaveWindow)
    window.addEventListener('blur', clearPointer)
    cleanup(() => {
      clearTimeout(timer)
      cancelAnimationFrame(frame)
      frame = 0
      clearPointer()
      greeting.value = false
      play.value = 'rest'
      window.removeEventListener('pointermove', movePointer)
      window.removeEventListener('pointerout', leaveWindow)
      window.removeEventListener('blur', clearPointer)
    })
  })
  onMounted(() => {
    stopMotion = onMotionChange(value => { reduced.value = value })
    observer = new IntersectionObserver(([entry]) => { visible.value = entry.isIntersecting })
    observer.observe(sprite.value!)
    document.addEventListener('visibilitychange', visibilityChanged)
  })
  onBeforeUnmount(() => {
    observer?.disconnect()
    stopMotion?.()
    bounce?.cancel()
    document.removeEventListener('visibilitychange', visibilityChanged)
  })
  return { pose, gaze, gestureMs, greet, finishWalkLeg }
}
