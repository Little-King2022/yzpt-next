import { describe, expect, it } from 'vitest'
import type { Job } from '../../src/stores/workbench'
import { filterTaskJobs } from '../../src/documents/taskCenter'

const jobs: Job[] = [
  {
    id: 'first',
    type: 'code',
    title: '原生代码',
    state: 'succeeded',
    progress: 1,
    message: '已完成',
    params: { observation_id: 'wheat' },
    created_at: '',
  },
  {
    id: 'second',
    type: 'preprocess',
    title: 'RGB 裁剪',
    state: 'failed',
    progress: 1,
    message: '找不到输入影像',
    params: { target_observation_id: 'maize', observation_id: 'wheat' },
    created_at: '',
  },
  {
    id: 'third',
    type: 'code',
    title: '原生代码',
    state: 'running',
    progress: 0.4,
    message: '正在处理',
    params: {},
    created_at: '',
  },
]
const observations = new Map([
  ['wheat', '盐城小麦'],
  ['maize', '邓州玉米'],
])

describe('task center filtering', () => {
  it('combines state and case-insensitive search without changing job order', () => {
    expect(filterTaskJobs(jobs, '  rgb   玉米 ', 'failed', observations)).toEqual([jobs[1]])
    expect(filterTaskJobs(jobs, 'RGB', 'succeeded', observations)).toEqual([])
    expect(filterTaskJobs(jobs, '', '', observations)).toEqual(jobs)
  })

  it('finds feedback and exact job identifiers and uses the target observation', () => {
    expect(filterTaskJobs(jobs, '输入影像', '', observations)).toEqual([jobs[1]])
    expect(filterTaskJobs(jobs, 'third', '', observations)).toEqual([jobs[2]])
    expect(filterTaskJobs(jobs, '盐城', '', observations)).toEqual([jobs[0]])
  })

  it('keeps the caller scope when a precise task is open', () => {
    expect(filterTaskJobs([jobs[0]], '原生代码', '', observations)).toEqual([jobs[0]])
    expect(filterTaskJobs([jobs[0]], '', 'running', observations)).toEqual([])
  })
})
