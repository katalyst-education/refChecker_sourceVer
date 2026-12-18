import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import useDetailActions from './useDetailActions'

const refs = vi.hoisted(() => ({
  getReferenceSearchOperation: () => null, isSuggesting: () => false, handleEditMetadata: vi.fn(() => Promise.resolve({ created: true })),
}))
vi.mock('../../hooks/useReferenceActions', () => ({ default: () => refs }))
const corrections = vi.hoisted(() => ({
  decisions: {}, correctionPending: {}, correctionErrors: {}, keepOriginal: vi.fn(), undoKeepOriginal: vi.fn(),
}))
vi.mock('../../hooks/useCorrectionActions', () => ({ default: () => corrections }))
vi.mock('../../utils/api', () => ({ removeSeenReference: vi.fn() }))

// V7: the offer goes through the manual-edit path (re-verified, attributed to the user).
describe('useDetailActions verified authors', () => {
  it('submits only the verified author list as a user edit', async () => {
    const raw = {
      ref_uid: 'r1', title: 'Paper', status: 'error',
      errors: [{ error_type: 'author', cited_value: 'B. Two', actual_value: 'A. One; B. Two' }],
    }
    const { result } = renderHook(() => useDetailActions({ checkId: 5, format: 'apa', canMove: false }))
    const row = { ref: raw, raw, position: 0, id: 'r1', status: 'error' }
    const actions = result.current.forRow(row)
    expect(actions.verifiedAuthors).toEqual(['A. One', 'B. Two'])
    await actions.on.takeVerifiedAuthors()
    expect(refs.handleEditMetadata).toHaveBeenCalledWith(raw, 0, { authors: ['A. One', 'B. Two'] })
  })
})

describe('useDetailActions keep original verdict', () => {
  it('passes the chosen verdict and the undo on to the shared correction actions', () => {
    const raw = { ref_uid: 'r2', title: 'Paper', status: 'warning', warnings: [{ warning_type: 'year' }] }
    const { result } = renderHook(() => useDetailActions({ checkId: 5, format: 'apa', canMove: false }))
    const actions = result.current.forRow({ ref: raw, raw, position: 3, id: 'r2', status: 'warning' })
    actions.on.keep('unverified')
    expect(corrections.keepOriginal).toHaveBeenCalledWith(raw, 3, 'r2', 'unverified')
    actions.on.undoKeep()
    expect(corrections.undoKeepOriginal).toHaveBeenCalledWith(raw, 3, 'r2')
  })
})
