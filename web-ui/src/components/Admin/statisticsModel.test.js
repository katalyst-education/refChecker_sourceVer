import { describe, expect, it } from 'vitest'
import { breakdownRows, busiestDay, formatMinutes, per100, pickLabelIndices, windowLabel } from './statisticsModel'

describe('statisticsModel', () => {
  it('formats the average duration as minutes and seconds', () => {
    expect(formatMinutes(160000)).toBe('2:40')
    expect(formatMinutes(4200)).toBe('0:04')
    expect(formatMinutes(0)).toBe('—')
    expect(formatMinutes(null)).toBe('—')
  })

  it('gives findings as a rate per 100 references, and nothing without a base', () => {
    expect(per100(412, 11204)).toBe('3.7 per 100 references')
    expect(per100(0, 800)).toBe('0.0 per 100 references')
    expect(per100(1200, 800)).toBe('150.0 per 100 references')
    expect(per100(3, 0)).toBeNull()
    expect(per100(undefined, 10)).toBeNull()
  })

  it('labels the first, the middle and the last day of a month', () => {
    expect(pickLabelIndices(30)).toEqual([0, 15, 29])
    expect(pickLabelIndices(2)).toEqual([0, 1])
    expect(pickLabelIndices(0)).toEqual([])
  })

  it('names known breakdown keys, keeps unknown ones and sorts by share', () => {
    expect(breakdownRows('source_types', [{ name: 'text', count: 9 }, { name: 'file', count: 71 }, { name: 'batch', count: 20 }, { name: 'none', count: 0 }])).toEqual([
      { key: 'file', label: 'Uploaded file', count: 71, percent: 71 },
      { key: 'batch', label: 'Bulk', count: 20, percent: 20 },
      { key: 'text', label: 'Pasted text', count: 9, percent: 9 },
    ])
    expect(breakdownRows('models', [{ name: 'vllm / ds41', count: 1 }])[0].label).toBe('vllm / ds41')
    expect(breakdownRows('models', undefined)).toEqual([])
  })

  it('shows readable failure classes and folds legacy exception names into Other', () => {
    expect(breakdownRows('failure_classes', [
      { name: 'unreadable_file', count: 4 }, { name: 'ValueError', count: 2 }, { name: 'HTTPError', count: 1 },
    ])).toEqual([
      { key: 'unreadable_file', label: 'Unreadable file', count: 4, percent: 57 },
      { key: 'other', label: 'Other', count: 3, percent: 43 },
    ])
  })

  it('finds the busiest day and describes the window', () => {
    expect(busiestDay([{ day: 'a', checks: 3 }, { day: 'b', checks: 19 }, { day: 'c', checks: 7 }])).toMatchObject({ day: 'b', checks: 19 })
    expect(busiestDay([{ day: 'a', checks: 0 }])).toBeNull()
    expect(windowLabel(30)).toBe('last 30 days')
    expect(windowLabel(0)).toBe('all time')
  })
})
