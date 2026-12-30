import { describe, expect, it } from 'vitest'
import { availabilityTone, sourceCountText, summarizeHealth } from './databaseHealth'

describe('availabilityTone', () => {
  it('is green from 75% to 100%', () => {
    expect(availabilityTone(4, 4)).toBe('success')
    expect(availabilityTone(3, 4)).toBe('success')
  })

  it('is yellow from 45% up to 75%', () => {
    expect(availabilityTone(7, 10)).toBe('warning')
    expect(availabilityTone(9, 20)).toBe('warning')
    expect(availabilityTone(1, 2)).toBe('warning')
  })

  it('is red below 45%', () => {
    expect(availabilityTone(4, 10)).toBe('error')
    expect(availabilityTone(0, 3)).toBe('error')
  })

  it('is muted when nothing is active', () => {
    expect(availabilityTone(0, 0)).toBe('muted')
  })
})

describe('sourceCountText', () => {
  it('words every database count the same way', () => {
    expect(sourceCountText(14, 16, 'available')).toBe('14 of 16 active sources available')
    expect(sourceCountText(3, 12, 'searched')).toBe('3 of 12 active sources searched')
    expect(sourceCountText(12, null, 'searched')).toBe('12 active sources searched')
    expect(sourceCountText(1, null, 'searched')).toBe('1 active source searched')
    expect(sourceCountText(1, 1, 'available')).toBe('1 of 1 active source available')
  })

  it('takes the home and panel numbers from the same health summary', () => {
    const providers = [
      { provider: 'a', status: 'ok' }, { provider: 'b', status: 'failed' },
      { provider: 'c', status: 'disabled' }, { provider: 'd', status: 'ok', enabled: false },
    ]
    const { active, available } = summarizeHealth(providers)
    expect(sourceCountText(available, active.length, 'available')).toBe('1 of 2 active sources available')
  })
})
