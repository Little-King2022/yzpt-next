import { onBeforeUnmount, onMounted, ref } from 'vue'
import { t, format } from '../app/i18n'

const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
let users = 0

/** Shared one-second clock; ticks only while a component that uses it is mounted. */
export function useNow() {
  onMounted(() => {
    if (!users++) {
      now.value = Date.now()
      timer = setInterval(() => (now.value = Date.now()), 1000)
    }
  })
  onBeforeUnmount(() => {
    if (!--users && timer) clearInterval(timer)
  })
  return now
}

export function parseTime(value: unknown) {
  if (!value) return null
  const time = new Date(String(value)).getTime()
  return Number.isNaN(time) ? null : time
}

const two = (value: number) => String(value).padStart(2, '0')
const clockTime = (date: Date) => `${two(date.getHours())}:${two(date.getMinutes())}`

/** Under an hour: "5 分钟前"; today: "14:00"; this year: "11-25 10:00"; earlier: "2025-11-25 10:00". */
export function messageTime(value: unknown, at: number) {
  const time = parseTime(value)
  if (time === null) return ''
  const date = new Date(time),
    current = new Date(at),
    elapsed = Math.max(0, at - time)
  if (elapsed < 60_000) return t('justNow')
  if (elapsed < 3_600_000) return format('minutesAgo', Math.floor(elapsed / 60_000))
  if (date.toDateString() === current.toDateString()) return clockTime(date)
  const day = `${two(date.getMonth() + 1)}-${two(date.getDate())} ${clockTime(date)}`
  return date.getFullYear() === current.getFullYear() ? day : `${date.getFullYear()}-${day}`
}

export function fullTime(value: unknown) {
  const time = parseTime(value)
  if (time === null) return ''
  const date = new Date(time)
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())} ${clockTime(date)}:${two(date.getSeconds())}`
}

/** "8 秒", "2 分 05 秒", "1 时 03 分"; sub-ten-second runs keep one decimal. */
export function formatDuration(ms: number) {
  const seconds = Math.max(0, ms) / 1000
  if (seconds < 10) return t('durationSeconds').replace('{n}', seconds.toFixed(1))
  const whole = Math.round(seconds)
  if (whole < 60) return t('durationSeconds').replace('{n}', String(whole))
  if (whole < 3600)
    return t('durationMinutes').replace('{n}', String(Math.floor(whole / 60))).replace('{s}', two(whole % 60))
  return t('durationHours')
    .replace('{n}', String(Math.floor(whole / 3600)))
    .replace('{s}', two(Math.floor((whole % 3600) / 60)))
}
