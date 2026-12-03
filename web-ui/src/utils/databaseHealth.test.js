import { describe, expect, it } from 'vitest'
import { availabilityTone } from './databaseHealth'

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
