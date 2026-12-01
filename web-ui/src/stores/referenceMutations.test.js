import { beforeEach, describe, expect, it, vi } from 'vitest'

beforeEach(() => vi.resetModules())

const references = () => [
  { ref_uid: 'first', index: 26, title: 'First reference', status: 'warning', warnings: [{ message: 'Wrong year' }],
    corrected_reference: { year: 2024, doi: '10.1234/example', arxiv_id: '2401.12345', venue: 'Journal',
      volume: '13', issue: '4', pages: '100–110', article_number: '1234', edition: '3rd',
      publisher: 'University Press', series: 'Materials', isbn: '9780123456789', url: 'https://example.org/work' } },
  { ref_uid: 'second', index: 26, title: 'Second reference', status: 'verified' },
]

describe('live and historical reference actions', () => {
  it.each(['live', 'history'])('removes exactly the selected UID from the %s check', async (surface) => {
    const { useCheckStore: live } = await import('./useCheckStore')
    const { useHistoryStore: history } = await import('./useHistoryStore')
    const rows = references()
    live.setState({ references: rows })
    history.setState({ selectedCheck: { id: 1, results: rows } })
    if (surface === 'live') live.getState().removeReference('uid:first')
    else history.getState().optimisticRemoveReference('uid:first')
    const remaining = surface === 'live' ? live.getState().references : history.getState().selectedCheck.results
    expect(remaining.map(row => row.ref_uid)).toEqual(['second'])
  })

  it.each([
    ['live', false], ['live', true], ['history', false], ['history', true],
  ])('restores originally absent citation fields on %s (bulk reset: %s)', async (surface, bulk) => {
    const { useCheckStore: live } = await import('./useCheckStore')
    const { useHistoryStore: history } = await import('./useHistoryStore')
    const original = references()
    live.setState({ references: original })
    history.setState({ selectedCheck: { id: 1, results: original } })
    const read = () => surface === 'live' ? live.getState().references : history.getState().selectedCheck.results
    if (surface === 'live') live.getState().applyCorrectionInStore('uid:first')
    else history.getState().optimisticApplyCorrection('uid:first')
    expect(read()[0]).toMatchObject({ status: 'warning', doi: '10.1234/example' })
    expect(read()[0].warnings).toEqual(original[0].warnings)
    expect(read()[0]).toMatchObject(original[0].corrected_reference)
    expect(read()[1]).toEqual(original[1])
    if (surface === 'live') {
      if (bulk) live.getState().revertAllCorrections()
      else live.getState().revertCorrectionInStore('uid:first')
    } else {
      if (bulk) history.getState().revertAllOptimisticCorrections()
      else history.getState().optimisticRevertCorrection('uid:first')
    }
    expect(read()[0]).toMatchObject({ title: 'First reference', status: 'warning' })
    for (const field of Object.keys(original[0].corrected_reference)) expect(read()[0]).not.toHaveProperty(field)
    expect(read()[1]).toEqual(original[1])
  })

  it.each(['live', 'history'])('preserves cited snapshots and pending findings during a %s preview', async surface => {
    const { useCheckStore: live } = await import('./useCheckStore')
    const { useHistoryStore: history } = await import('./useHistoryStore')
    const [original, neighbour] = references()
    original.cited_metadata = { title: original.title, authors: ['Cited Author'], year: 2020 }
    original.corrected_reference = { year: 2024 }
    live.setState({ references: [original, neighbour] })
    history.setState({ selectedCheck: { id: 1, results: [original, neighbour] } })
    if (surface === 'live') live.getState().applyCorrectionInStore('uid:first')
    else history.getState().optimisticApplyCorrection('uid:first')
    const read = () => surface === 'live' ? live.getState().references : history.getState().selectedCheck.results
    expect(read()[0].cited_metadata.year).toBe(2024)
    expect(read()[0].warnings).toEqual(original.warnings)
    expect(read()[0]._pre_correction.cited_metadata.year).toBe(2020)
    if (surface === 'live') live.getState().revertCorrectionInStore('uid:first')
    else history.getState().optimisticRevertCorrection('uid:first')
    expect(read()[0]).toEqual(original)
    expect(read()[1]).toEqual(neighbour)
  })

  it('replaces historical derived data with the authoritative correction response', async () => {
    const { useHistoryStore: history } = await import('./useHistoryStore')
    const [original, neighbour] = references()
    original.verified_doi = '10.1000/stale'
    history.setState({ selectedCheck: { id: 1, results: [original, neighbour] }, history: [] })
    const updated = { ref_uid: 'first', index: 26, title: original.title, status: 'warning',
      warnings: [{ error_type: 'author', error_details: 'Still needs author review' }], _pre_correction: original }
    history.getState().updateHistoryReference(1, 0, updated, { replace: true })
    expect(history.getState().selectedCheck.results[0]).toEqual(updated)
    expect(history.getState().selectedCheck.results[0]).not.toHaveProperty('verified_doi')
    expect(history.getState().selectedCheck.results[1]).toEqual(neighbour)
  })
})
