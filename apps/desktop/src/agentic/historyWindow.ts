/** Measured row heights with logarithmic offset lookup; no DOM or Vue dependencies. */
export class HistoryHeights {
  ids: string[] = []
  private positions = new Map<string, number>()
  private measured = new Map<string, number>()
  private values: number[] = []
  private tree: number[] = [0]
  constructor(readonly estimate = 420) {}
  reset(ids: string[]) {
    this.ids = ids
    this.positions = new Map(ids.map((id, index) => [id, index]))
    this.values = ids.map(id => this.measured.get(id) ?? this.estimate)
    this.tree = Array(ids.length + 1).fill(0)
    this.values.forEach((height, index) => this.add(index, height))
  }
  private add(index: number, delta: number) {
    for (let at = index + 1; at < this.tree.length; at += at & -at) this.tree[at] += delta
  }
  measure(id: string, height: number) {
    if (!Number.isFinite(height) || height <= 0) return false
    const index = this.positions.get(id)
    this.measured.set(id, height)
    if (index === undefined || Math.abs(this.values[index] - height) < 0.5) return false
    this.add(index, height - this.values[index])
    this.values[index] = height
    return true
  }
  offset(index: number) {
    let result = 0
    for (let at = Math.min(index, this.ids.length); at > 0; at -= at & -at) result += this.tree[at]
    return result
  }
  get total() { return this.offset(this.ids.length) }
  index(id: string) { return this.positions.get(id) ?? -1 }
  at(offset: number) {
    let index = 0, accumulated = 0
    for (let bit = 2 ** Math.floor(Math.log2(this.ids.length || 1)); bit; bit = Math.floor(bit / 2)) {
      const next = index + bit
      if (next < this.tree.length && accumulated + this.tree[next] <= offset) {
        index = next
        accumulated += this.tree[next]
      }
    }
    return Math.max(0, Math.min(index, this.ids.length - 1))
  }
  window(top: number, viewport: number) {
    const first = this.at(Math.max(0, top))
    const start = Math.max(0, first - 2)
    const end = Math.min(this.ids.length, this.at(top + viewport) + 3)
    return { start, end }
  }
}
