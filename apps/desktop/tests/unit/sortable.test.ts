import { describe, expect, it } from 'vitest'
import { moved } from '../../src/app/sortable'

describe('explorer reordering', () => {
  const ids = ['a', 'b', 'c', 'd']
  it('moves one step or to either edge', () => {
    expect(moved(ids, 'c', -1)).toEqual(['a', 'c', 'b', 'd'])
    expect(moved(ids, 'b', 1)).toEqual(['a', 'c', 'b', 'd'])
    expect(moved(ids, 'c', 'top')).toEqual(['c', 'a', 'b', 'd'])
    expect(moved(ids, 'b', 'bottom')).toEqual(['a', 'c', 'd', 'b'])
  })
  it('reports no change at the edges or for unknown ids', () => {
    expect(moved(ids, 'a', -1)).toBeNull()
    expect(moved(ids, 'a', 'top')).toBeNull()
    expect(moved(ids, 'd', 1)).toBeNull()
    expect(moved(ids, 'x', 1)).toBeNull()
  })
  it('never mutates the input order', () => {
    moved(ids, 'd', 'top')
    expect(ids).toEqual(['a', 'b', 'c', 'd'])
  })
})
