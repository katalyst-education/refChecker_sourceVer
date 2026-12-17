import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import CardActions from './CardActions'

const on = () => ({ apply: vi.fn(), keep: vi.fn(), deepSearch: vi.fn(), takeVerifiedAuthors: vi.fn() })
const row = { status: 'error' }

// V7: Apply stays off for author-list mismatches; the verified list is offered instead.
describe('CardActions verified authors', () => {
  it('offers the verified author list when Apply has nothing safe to apply', () => {
    const handlers = on()
    render(<CardActions row={row} canApply={false} verifiedAuthors={['A. One', 'B. Two']} on={handlers} />)
    expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull()
    const button = screen.getByRole('button', { name: 'Use verified authors' })
    expect(button).toHaveAttribute('title', 'Replace the cited authors with the verified list: A. One; B. Two')
    fireEvent.click(button)
    expect(handlers.takeVerifiedAuthors).toHaveBeenCalledTimes(1)
    expect(handlers.apply).not.toHaveBeenCalled()
  })

  it('keeps the regular Apply when a correction is available or nothing is offered', () => {
    render(<CardActions row={row} canApply verifiedAuthors={['A. One']} on={on()} />)
    expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Use verified authors' })).toBeNull()
  })

  it('disables the offer while the reference is being checked again', () => {
    render(<CardActions row={row} canApply={false} verifiedAuthors={['A. One']} searching on={on()} />)
    expect(screen.getByRole('button', { name: 'Use verified authors' })).toBeDisabled()
  })
})
