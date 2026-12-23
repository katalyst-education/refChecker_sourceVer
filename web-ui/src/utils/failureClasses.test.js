import { describe, expect, it } from 'vitest'
import { failureClassExplanation, failureClassLabel } from './failureClasses'

describe('failure classes', () => {
  it('names stored classes and treats legacy exception names as Other', () => {
    expect(failureClassLabel('unreadable_file')).toBe('Unreadable file')
    expect(failureClassLabel('source_unavailable')).toBe('Source not reachable')
    expect(failureClassLabel('timeout')).toBe('Timeout')
    expect(failureClassLabel('ValueError')).toBe('Other')
    expect(failureClassLabel('constructor')).toBe('Other')
  })

  it('explains what the user can do only for known causes', () => {
    expect(failureClassExplanation('unreadable_file')).toMatch(/could not be read/)
    expect(failureClassExplanation('ValueError')).toBeNull()
    expect(failureClassExplanation(null)).toBeNull()
  })
})
