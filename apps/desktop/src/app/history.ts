// SPDX-License-Identifier: AGPL-3.0-only
export class History<T> {
  private past: T[] = []
  private future: T[] = []
  private current: T
  constructor(current: T) {
    this.current = structuredClone(current)
  }
  get canUndo() {
    return this.past.length > 0
  }
  get canRedo() {
    return this.future.length > 0
  }
  push(next: T) {
    this.past.push(this.current)
    if (this.past.length > 100) this.past.shift()
    this.current = structuredClone(next)
    this.future = []
    return structuredClone(this.current)
  }
  undo() {
    if (this.canUndo) {
      this.future.push(this.current)
      this.current = this.past.pop()!
    }
    return structuredClone(this.current)
  }
  redo() {
    if (this.canRedo) {
      this.past.push(this.current)
      this.current = this.future.pop()!
    }
    return structuredClone(this.current)
  }
}
