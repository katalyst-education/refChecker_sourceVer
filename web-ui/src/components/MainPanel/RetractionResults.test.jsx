import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RetractionResults from './RetractionResults'

const getCheckRetractions = vi.hoisted(() => vi.fn())
vi.mock('../../utils/api', () => ({ getCheckRetractions }))

const clean = { results: [], clean: 2, no_doi: 0, unknown: 0, pending: 0 }

beforeEach(() => getCheckRetractions.mockReset())
afterEach(() => vi.useRealTimers())

describe('Retraction screening results', () => {
  it.each([
    ['clear results', clean],
    ['unknown results', { ...clean, clean: 0, no_doi: 1, unknown: 1 }],
  ])('renders nothing for %s', async (_label, data) => {
    getCheckRetractions.mockResolvedValue({ data })
    const { container } = render(<RetractionResults checkId={12} />)

    await act(async () => {})
    expect(container).toBeEmptyDOMElement()
    expect(getCheckRetractions).toHaveBeenCalledExactlyOnceWith(12)
  })

  it('polls pending lookups and shows a retracted work with its DOI', async () => {
    vi.useFakeTimers()
    getCheckRetractions
      .mockResolvedValueOnce({ data: { ...clean, clean: 0, pending: 1 } })
      .mockResolvedValueOnce({ data: {
        ...clean, clean: 0,
        results: [{ index: 4, status: 'retracted', title: 'A retracted paper', doi: '10.1000/retracted' }],
      } })
    const { container } = render(<RetractionResults checkId={12} />)
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(container).toBeEmptyDOMElement()
    await act(() => vi.advanceTimersByTimeAsync(1500))
    expect(screen.getByRole('alert')).toHaveTextContent('1 reference flagged as retracted by OpenAlex.')
    expect(screen.getByRole('link', { name: 'DOI ↗' })).toHaveAttribute('href', 'https://doi.org/10.1000/retracted')
    await act(() => vi.advanceTimersByTimeAsync(3000))
    expect(getCheckRetractions).toHaveBeenCalledTimes(2)
  })

  it('refreshes for updated references and clears a previous finding', async () => {
    getCheckRetractions
      .mockResolvedValueOnce({ data: {
        ...clean, results: [{ index: 4, status: 'retracted', title: 'A retracted paper', doi: '10.1000/retracted' }],
      } })
      .mockResolvedValueOnce({ data: clean })
    const { container, rerender } = render(<RetractionResults checkId={12} references={[]} />)
    expect(await screen.findByRole('alert')).toBeVisible()

    rerender(<RetractionResults checkId={12} references={[{ doi: '10.1000/new' }]} />)
    await act(async () => {})
    expect(container).toBeEmptyDOMElement()
    expect(getCheckRetractions).toHaveBeenCalledTimes(2)
  })
})
