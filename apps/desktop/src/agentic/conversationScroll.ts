/** Layout growth and scroll anchoring must not be mistaken for the reader scrolling up. */
export function followsAfterScroll(following: boolean, previousTop: number, top: number, gap: number) {
  return gap < 64 || (following && top >= previousTop)
}
