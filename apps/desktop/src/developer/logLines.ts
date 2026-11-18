export type LogLevel = 'debug' | 'info' | 'warning' | 'error'
export interface LogLine {
  index: number
  text: string
  level: LogLevel
}

const LEVEL =
  /\|\s*(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\s*\||\[(debug|verbose|silly|info|warn|error)\]/i

/**
 * Loguru (`… | WARNING | …`) and electron-log (`[… ] [warn] …`) lines carry their level; lines
 * without one (tracebacks, child stderr continuation) inherit the previous entry's level.
 */
export function parseLog(lines: string[]): LogLine[] {
  let previous: LogLevel = 'info'
  return lines.map((raw, index) => {
    const text = raw.replace(/\r?\n$/, '')
    const match = LEVEL.exec(text)
    if (match) {
      const value = (match[1] || match[2]).toLowerCase()
      previous =
        value === 'error' || value === 'critical'
          ? 'error'
          : value === 'warning' || value === 'warn'
            ? 'warning'
            : value === 'info' || value === 'success'
              ? 'info'
              : 'debug'
    }
    return { index, text, level: previous }
  })
}

const RANK: Record<LogLevel, number> = { debug: 0, info: 1, warning: 2, error: 3 }
export function filterLog(lines: LogLine[], minimum: LogLevel, query: string): LogLine[] {
  const needle = query.trim().toLowerCase()
  return lines.filter(
    (line) =>
      RANK[line.level] >= RANK[minimum] && (!needle || line.text.toLowerCase().includes(needle)),
  )
}
