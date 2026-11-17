<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * Live oscilloscope for dictation: the microphone waveform drawn as a smooth trace that tapers
 * to the centre line at both ends, with a fading afterimage of the previous frame. Gain adapts
 * so quiet speech is still visible without loud speech clipping.
 */
const props = defineProps<{ analyser?: AnalyserNode }>()

const POINTS = 56
const canvas = ref<HTMLCanvasElement>()
const startedAt = performance.now()
const elapsed = ref(0)
let frame = 0
let gain = 4
let previous: number[] = []
let samples: Float32Array<ArrayBuffer> | undefined

const clock = computed(() => {
  const seconds = Math.floor(elapsed.value / 1000)
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
})

function trace(context: CanvasRenderingContext2D, points: number[], width: number, height: number) {
  const mid = height / 2
  context.beginPath()
  context.moveTo(0, mid)
  for (let i = 1; i < points.length; i++) {
    const x0 = ((i - 1) / (points.length - 1)) * width,
      x1 = (i / (points.length - 1)) * width
    const y0 = mid - points[i - 1] * (mid - 1.5),
      y1 = mid - points[i] * (mid - 1.5)
    context.quadraticCurveTo(x0, y0, (x0 + x1) / 2, (y0 + y1) / 2)
  }
  context.lineTo(width, mid)
}

function draw(now: number) {
  frame = requestAnimationFrame(draw)
  elapsed.value = now - startedAt
  const element = canvas.value,
    analyser = props.analyser
  const context = element?.getContext('2d')
  if (!element || !context) return
  const ratio = window.devicePixelRatio || 1
  const width = element.clientWidth,
    height = element.clientHeight
  if (element.width !== Math.round(width * ratio)) element.width = Math.round(width * ratio)
  if (element.height !== Math.round(height * ratio)) element.height = Math.round(height * ratio)
  context.setTransform(ratio, 0, 0, ratio, 0, 0)
  context.clearRect(0, 0, width, height)

  const points = new Array<number>(POINTS).fill(0)
  if (analyser) {
    if (samples?.length !== analyser.fftSize) samples = new Float32Array(analyser.fftSize)
    analyser.getFloatTimeDomainData(samples)
    const span = samples.length / POINTS
    let peak = 0
    for (let i = 0; i < POINTS; i++) {
      let sum = 0
      for (let j = Math.floor(i * span); j < Math.floor((i + 1) * span); j++) sum += samples[j]
      points[i] = sum / span
      peak = Math.max(peak, Math.abs(points[i]))
    }
    gain += (Math.min(9, 0.85 / Math.max(peak, 0.012)) - gain) * 0.08
    for (let i = 0; i < POINTS; i++) {
      const taper = Math.sin((Math.PI * i) / (POINTS - 1)) ** 1.4
      points[i] = Math.max(-1, Math.min(1, points[i] * gain)) * taper
    }
  }

  const color = getComputedStyle(element).color
  context.lineJoin = context.lineCap = 'round'
  if (previous.length) {
    trace(context, previous, width, height)
    context.globalAlpha = 0.28
    context.lineWidth = 1.2
    context.strokeStyle = color
    context.stroke()
  }
  trace(context, points, width, height)
  context.globalAlpha = 0.1
  context.fillStyle = color
  context.fill()
  context.globalAlpha = 1
  context.lineWidth = 1.6
  context.stroke()
  previous = points
}

onMounted(() => (frame = requestAnimationFrame(draw)))
onBeforeUnmount(() => cancelAnimationFrame(frame))
</script>
<template>
  <span class="voice-scope" role="img" :aria-label="clock">
    <canvas ref="canvas" />
    <span class="voice-clock">{{ clock }}</span>
  </span>
</template>
<style scoped>
.voice-scope {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 28px;
  padding: 0 10px 0 8px;
  margin-left: 2px;
  border-radius: 14px;
  color: var(--yz-danger);
  background: color-mix(in srgb, var(--yz-danger) 8%, transparent);
}
.voice-scope canvas {
  display: block;
  width: 112px;
  height: 22px;
}
.voice-clock {
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  color: color-mix(in srgb, var(--yz-danger) 80%, var(--yz-text));
}
</style>
