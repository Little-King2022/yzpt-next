/**
 * Decorative trial-field backdrop for the backend restart overlay: rows of plots in blocks, with a
 * survey line sweeping the blocks in a lawnmower pattern. Purely visual; it shows no data.
 */
export type FieldMode = 'scan' | 'gather' | 'rest' | 'alert'

type Rgb = [number, number, number]

interface Plot {
  x: number
  y: number
  strip: number
  center: number
  vigor: number
  tone: number
  distance: number
}

const PLOT_W = 22
const PLOT_H = 12
const GAP_X = 7
const GAP_Y = 6
const ROWS_PER_BLOCK = 3
const ALLEY = 14
const MARGIN = 80
/** Survey speed in CSS pixels per scan-second. */
const SPEED = 300
/** Afterglow of a surveyed plot, in scan-seconds. */
const GLOW = 8
const LEVELS = 18

function parseColor(value: string, fallback: Rgb): Rgb {
  const text = value.trim()
  const hex = /^#([0-9a-f]{6})$/i.exec(text)
  if (hex) {
    const number = parseInt(hex[1], 16)
    return [(number >> 16) & 255, (number >> 8) & 255, number & 255]
  }
  const rgb = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i.exec(text)
  return rgb ? [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])] : fallback
}

function mix(a: Rgb, b: Rgb, amount: number): Rgb {
  return [0, 1, 2].map((index) => Math.round(a[index] + (b[index] - a[index]) * amount)) as Rgb
}

const rgba = (color: Rgb, alpha: number) => `rgba(${color[0]},${color[1]},${color[2]},${alpha.toFixed(3)})`

/** Deterministic per-plot variation so the field reads as living plants, not a flat grid. */
function hash(column: number, row: number) {
  let value = (column * 374761393 + row * 668265263) | 0
  value = Math.imul(value ^ (value >>> 13), 1274126177)
  return ((value ^ (value >>> 16)) >>> 0) / 4294967295
}

function palette() {
  const style = getComputedStyle(document.documentElement)
  const read = (name: string, fallback: Rgb) => parseColor(style.getPropertyValue(name), fallback)
  const accent = read('--yz-accent', [15, 92, 74])
  return {
    base: read('--yz-border-strong', [200, 205, 213]),
    lit: [accent, read('--yz-data', [47, 125, 98]), mix(accent, [255, 255, 255], 0.28)] as Rgb[],
    warn: read('--yz-warning', [154, 93, 10]),
    scan: accent,
  }
}

export function createRestartField(canvas: HTMLCanvasElement, reduced: () => boolean) {
  const context = canvas.getContext('2d')
  const base = document.createElement('canvas')
  let width = 0,
    height = 0,
    ratio = 1
  let plots: Plot[] = []
  let strips: { top: number; bottom: number }[] = []
  let colors = palette()
  let mode: FieldMode = 'scan'
  let clock = 0,
    speed = 1,
    scanner = 1,
    gather = 0,
    gatherFrom = 0,
    alert = 0
  let last = 0,
    frame = 0,
    stopped = false

  function layout() {
    const box = canvas.getBoundingClientRect()
    width = Math.max(1, Math.round(box.width))
    height = Math.max(1, Math.round(box.height))
    ratio = Math.min(2, window.devicePixelRatio || 1)
    for (const target of [canvas, base]) {
      target.width = Math.round(width * ratio)
      target.height = Math.round(height * ratio)
    }
    const columns = Math.ceil((width + GAP_X) / (PLOT_W + GAP_X)) + 1
    const blockHeight = ROWS_PER_BLOCK * (PLOT_H + GAP_Y) - GAP_Y
    const blocks = Math.ceil((height + ALLEY) / (blockHeight + ALLEY)) + 1
    const left = (width - (columns * (PLOT_W + GAP_X) - GAP_X)) / 2
    const top = (height - (blocks * (blockHeight + ALLEY) - ALLEY)) / 2
    plots = []
    strips = []
    const reach = Math.hypot(width / 2, height / 2)
    for (let block = 0; block < blocks; block++) {
      const blockTop = top + block * (blockHeight + ALLEY)
      strips.push({ top: blockTop, bottom: blockTop + blockHeight })
      for (let row = 0; row < ROWS_PER_BLOCK; row++) {
        const y = blockTop + row * (PLOT_H + GAP_Y)
        for (let column = 0; column < columns; column++) {
          const x = left + column * (PLOT_W + GAP_X)
          const variation = hash(column, block * ROWS_PER_BLOCK + row)
          plots.push({
            x, y, strip: block, center: x + PLOT_W / 2,
            vigor: 0.42 + 0.58 * variation,
            tone: Math.min(2, Math.floor(hash(row + 7, column + 3) * 3)),
            distance: Math.hypot(x + PLOT_W / 2 - width / 2, y + PLOT_H / 2 - height / 2) / reach,
          })
        }
      }
    }
    paintBase()
    if (reduced()) draw()
  }

  function paintBase() {
    const target = base.getContext('2d')
    if (!target) return
    target.setTransform(ratio, 0, 0, ratio, 0, 0)
    target.clearRect(0, 0, width, height)
    target.beginPath()
    for (const plot of plots) target.roundRect(plot.x, plot.y, PLOT_W, PLOT_H, 2.5)
    target.fillStyle = rgba(colors.base, 0.34)
    target.fill()
  }

  const span = () => width + MARGIN * 2
  const stripTime = () => span() / SPEED
  /** Scan-time at which the survey line last crossed a plot (or -Infinity). */
  function surveyed(plot: Plot) {
    const lane = stripTime()
    const cycle = lane * strips.length
    const offset = plot.strip % 2 ? width + MARGIN - plot.center : plot.center + MARGIN
    let pass = Math.floor(clock / cycle) * cycle + plot.strip * lane + offset / SPEED
    if (pass > clock) pass -= cycle
    return pass
  }

  function draw() {
    if (!context) return
    context.setTransform(ratio, 0, 0, ratio, 0, 0)
    context.clearRect(0, 0, width, height)
    context.drawImage(base, 0, 0, width, height)
    const still = reduced()
    const tones = colors.lit.map((color) => mix(color, colors.warn, alert))
    const buckets: Plot[][][] = tones.map(() => Array.from({ length: LEVELS }, () => []))
    for (const plot of plots) {
      let level = 0
      if (!still) {
        const elapsed = clock - surveyed(plot)
        if (elapsed >= 0) level = Math.exp(-elapsed / GLOW) * plot.vigor
      }
      // Restored: the field fills from the centre outward before the overlay lifts.
      const bloom = Math.min(1, Math.max(0, (gather * 1.6 - plot.distance) * 2.4))
      level = Math.max(level, bloom * plot.vigor * 0.82)
      const index = Math.min(LEVELS - 1, Math.round(level * (LEVELS - 1)))
      if (index > 0) buckets[plot.tone][index].push(plot)
    }
    for (let tone = 0; tone < tones.length; tone++) {
      for (let index = 1; index < LEVELS; index++) {
        const group = buckets[tone][index]
        if (!group.length) continue
        context.beginPath()
        for (const plot of group) context.roundRect(plot.x, plot.y, PLOT_W, PLOT_H, 2.5)
        context.fillStyle = rgba(tones[tone], (index / (LEVELS - 1)) * 0.78)
        context.fill()
      }
    }
    if (!still && scanner > 0.01 && strips.length) drawScanner()
  }

  function drawScanner() {
    if (!context) return
    const lane = stripTime()
    const strip = Math.floor(clock / lane) % strips.length
    const progress = (clock % lane) / lane
    const x = (strip % 2 ? 1 - progress : progress) * span() - MARGIN
    const { top, bottom } = strips[strip]
    const middle = (top + bottom) / 2
    const color = mix(colors.scan, colors.warn, alert)
    const glow = context.createRadialGradient(x, middle, 0, x, middle, 110)
    glow.addColorStop(0, rgba(color, 0.22 * scanner))
    glow.addColorStop(1, rgba(color, 0))
    context.fillStyle = glow
    context.fillRect(x - 110, middle - 110, 220, 220)
    const beam = context.createLinearGradient(0, top - 14, 0, bottom + 14)
    beam.addColorStop(0, rgba(color, 0))
    beam.addColorStop(0.5, rgba(color, 0.95 * scanner))
    beam.addColorStop(1, rgba(color, 0))
    context.fillStyle = beam
    context.fillRect(x - 1.25, top - 14, 2.5, bottom - top + 28)
  }

  function tick(now: number) {
    if (stopped) return
    const delta = Math.min(0.05, last ? (now - last) / 1000 : 0)
    last = now
    const targetSpeed = mode === 'gather' ? 2.6 : mode === 'scan' ? 1 : 0
    speed += (targetSpeed - speed) * Math.min(1, delta * 3)
    clock += delta * speed
    scanner += ((mode === 'scan' || mode === 'gather' ? 1 : 0) - scanner) * Math.min(1, delta * 4)
    alert += ((mode === 'alert' ? 1 : 0) - alert) * Math.min(1, delta * 3)
    if (mode === 'gather') gather = Math.min(1, (now - gatherFrom) / 900)
    else gather = Math.max(0, gather - delta * 1.5)
    draw()
    frame = requestAnimationFrame(tick)
  }

  function start() {
    cancelAnimationFrame(frame)
    last = 0
    if (reduced()) draw()
    else frame = requestAnimationFrame(tick)
  }

  const observer = new ResizeObserver(() => layout())
  observer.observe(canvas)
  layout()
  // Start mid-survey so the field already shows a wake on the first frame.
  clock = stripTime() * 1.35
  start()

  return {
    setMode(next: FieldMode) {
      if (next === mode) return
      if (next === 'gather') gatherFrom = performance.now()
      mode = next
      if (reduced()) {
        alert = next === 'alert' ? 1 : 0
        draw()
      }
    },
    /** Theme or motion preference changed. */
    refresh() {
      colors = palette()
      paintBase()
      start()
    },
    destroy() {
      stopped = true
      cancelAnimationFrame(frame)
      observer.disconnect()
    },
  }
}
