import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import ReferenceCard from './ReferenceCard'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useDocViewerStore } from '../../stores/useDocViewerStore'

const reference = {
  id: 3, index: 2, title: 'Cited paper', authors: ['A. Author'], year: 2020, status: 'verified', errors: [], warnings: [],
  citation_contexts: [{ sentence: 'As shown before [3], the effect holds.', marker: '[3]' }],
}

afterEach(() => {
  act(() => {
    useDocViewerStore.getState().clearCitation()
    useHistoryStore.setState({ selectedCheckId: null })
  })
})

describe('ReferenceCard: View in document', () => {
  it('requests the citation for the check the card is shown in', () => {
    useHistoryStore.setState({ selectedCheckId: 12 })
    render(<ReferenceCard reference={reference} index={2} isCheckComplete />)
    fireEvent.click(screen.getByTitle('Show citation contexts'))
    fireEvent.click(screen.getByRole('button', { name: 'View in document' }))

    expect(useDocViewerStore.getState().citation).toMatchObject({
      checkId: 12, refId: 'id:3', text: 'As shown before [3], the effect holds.',
    })
  })

  it('uses the UID when a later result adds it to the same card', () => {
    const { rerender } = render(<ReferenceCard reference={reference} index={2} isCheckComplete />)
    fireEvent.click(screen.getByTitle('Show citation contexts'))
    rerender(<ReferenceCard reference={{ ...reference, ref_uid: 'paper-three' }} index={2} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'View in document' }))

    expect(useDocViewerStore.getState().citation.refId).toBe('uid:paper-three')
  })
})
