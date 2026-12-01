import { describe, expect, it } from 'vitest'
import { previewCorrection, reconcileCorrectionResponse, revertCorrectionPreview, snapshotCorrectionFields } from './correctionFields'

describe('correction response and undo transport', () => {
  it('retains the full original row while previewing a partial correction', () => {
    const original = { title: 'Original', authors: [{ name: 'Cited Author' }], status: 'error',
      errors: [{ error_type: 'author', error_details: 'Remaining issue' }],
      cited_metadata: { title: 'Original', authors: [{ name: 'Cited Author' }], pages: '10-12' } }
    const preview = previewCorrection(original, { pages: '10-13', volume: '2', edition: '3rd ed.' })
    expect(preview.status).toBe('error')
    expect(preview.errors).toEqual(original.errors)
    expect(preview.cited_metadata.pages).toBe('10-13')
    expect(preview._pre_correction).toEqual(original)
    expect(revertCorrectionPreview(preview)).toEqual(original)
    expect(original.cited_metadata.pages).toBe('10-12')
  })

  it('keeps undo evidence across an authoritative response containing remaining issues', () => {
    const original = { title: 'Original', status: 'error', errors: [{ error_type: 'year' }] }
    const preview = previewCorrection(original, { year: 2024 })
    const updated = { title: 'Original', year: 2024, status: 'warning', errors: [], warnings: [{ error_type: 'author' }] }
    const reconciled = reconcileCorrectionResponse(preview, updated)
    expect(reconciled).toEqual({ ...updated, _pre_correction: original })
    expect(revertCorrectionPreview(reconciled)).toEqual(original)
    expect(reconciled).not.toHaveProperty('corrected_reference')
  })

  it('clears the undo marker when the server confirms restoration', () => {
    const preview = previewCorrection({ title: 'Original', status: 'warning' }, { year: 2024 })
    const response = { title: 'Original', status: 'warning', _pre_correction: { year: 2024 } }
    expect(reconcileCorrectionResponse(preview, response, true)).toEqual({ title: 'Original', status: 'warning' })
  })

  it('restores fields added by a correction to explicit absent values in requests', () => {
    const original = { title: 'Original', authors: [{ name: 'Cited Author' }] }
    const snapshot = snapshotCorrectionFields(original, true)
    expect(snapshot).toMatchObject({ title: 'Original', volume: null, issue: null, pages: null,
      article_number: null, edition: null, publisher: null, series: null, isbn: null })
    snapshot.authors[0].name = 'Edited'
    expect(original.authors[0].name).toBe('Cited Author')
  })
})
