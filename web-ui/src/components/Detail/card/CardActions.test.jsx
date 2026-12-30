import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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


// Keep original asks for the user's verdict: verified or unverified.
describe('CardActions keep original verdict', () => {
  const flagged = { status: 'warning', ref: { title: 'Paper' } }
  const handlersWithVerdict = () => ({ ...on(), undoKeep: vi.fn() })
  const openPrompt = () => {
    fireEvent.click(screen.getByRole('button', { name: 'Keep original' }))
    return screen.getByRole('group', { name: 'Keep the reference as cited and mark it as' })
  }

  it('offers exactly Verified, Unverified and Cancel and focuses the first choice', () => {
    const handlers = handlersWithVerdict()
    render(<CardActions row={flagged} canApply on={handlers} />)
    const prompt = openPrompt()
    expect(within(prompt).getAllByRole('button').map(button => button.textContent)).toEqual(['Verified', 'Unverified', 'Cancel'])
    expect(within(prompt).getByRole('button', { name: 'Verified' })).toHaveFocus()
    expect(handlers.keep).not.toHaveBeenCalled()
  })

  it.each([['Verified', 'verified'], ['Unverified', 'unverified']])('passes %s on and closes the prompt', async (name, verdict) => {
    const handlers = handlersWithVerdict()
    render(<CardActions row={flagged} canApply on={handlers} />)
    const choice = within(openPrompt()).getByRole('button', { name, exact: true })
    await act(async () => fireEvent.click(choice))
    expect(handlers.keep).toHaveBeenCalledWith(verdict)
    expect(screen.queryByRole('group', { name: 'Keep the reference as cited and mark it as' })).toBeNull()
  })

  it('cancels with the Cancel button and with Escape, returning focus to Keep original', () => {
    const handlers = handlersWithVerdict()
    render(<CardActions row={flagged} canApply on={handlers} />)
    fireEvent.click(within(openPrompt()).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('group')).toBeNull()
    expect(screen.getByRole('button', { name: 'Keep original' })).toHaveFocus()

    const prompt = openPrompt()
    // The card closes on an unhandled Escape; the prompt must consume it.
    const notPrevented = fireEvent.keyDown(within(prompt).getByRole('button', { name: 'Verified' }), { key: 'Escape' })
    expect(notPrevented).toBe(false)
    expect(screen.queryByRole('group')).toBeNull()
    expect(screen.getByRole('button', { name: 'Keep original' })).toHaveFocus()
    expect(handlers.keep).not.toHaveBeenCalled()
  })

  it('offers the prompt for unverified references too', async () => {
    const handlers = handlersWithVerdict()
    render(<CardActions row={{ status: 'unverified', ref: {} }} on={handlers} />)
    const choice = within(openPrompt()).getByRole('button', { name: 'Verified', exact: true })
    await act(async () => fireEvent.click(choice))
    expect(handlers.keep).toHaveBeenCalledWith('verified')
  })

  it('offers the same choices for a verified reference with an optional correction', () => {
    render(<CardActions row={{ status: 'verified', ref: {} }} canApply on={handlersWithVerdict()} />)
    expect(within(openPrompt()).getByRole('button', { name: 'Unverified', exact: true })).toBeVisible()
  })

  it('does not offer a verdict before the checker has produced a result', () => {
    render(<CardActions row={{ status: 'not-checked', ref: {} }} canApply on={handlersWithVerdict()} />)
    expect(screen.queryByRole('button', { name: 'Keep original', exact: true })).toBeNull()
  })

  it('returns focus to Keep original after a failed save so it can be retried', async () => {
    const handlers = handlersWithVerdict()
    handlers.keep.mockResolvedValue(false)
    render(<CardActions row={flagged} canApply on={handlers} />)
    fireEvent.click(within(openPrompt()).getByRole('button', { name: 'Verified', exact: true }))

    await waitFor(() => expect(screen.getByRole('button', { name: 'Keep original', exact: true })).toHaveFocus())
  })

  it('shows the decision with Undo instead of Apply / Keep original', async () => {
    const handlers = handlersWithVerdict()
    const ref = { user_verdict: { status: 'verified', original: { status: 'error' } } }
    render(<CardActions row={{ status: 'verified', ref }} canApply on={handlers} />)
    expect(screen.queryByRole('button', { name: 'Keep original' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull()
    expect(screen.getByText('You kept the reference as cited and marked it verified.')).toBeInTheDocument()
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Undo decision', exact: true })))
    expect(handlers.undoKeep).toHaveBeenCalledTimes(1)
  })

  it('moves focus to Undo after saving and back to Keep original after undoing', async () => {
    const handlers = handlersWithVerdict()
    handlers.keep.mockResolvedValue(true)
    handlers.undoKeep.mockResolvedValue(true)
    const verified = { status: 'verified', ref: { user_verdict: { status: 'verified' } } }
    const { rerender } = render(<CardActions row={flagged} canApply on={handlers} />)
    const choice = within(openPrompt()).getByRole('button', { name: 'Verified', exact: true })
    await act(async () => fireEvent.click(choice))
    rerender(<CardActions row={verified} on={handlers} />)
    const undo = screen.getByRole('button', { name: 'Undo decision', exact: true })
    expect(undo).toHaveFocus()

    await act(async () => fireEvent.click(undo))
    rerender(<CardActions row={flagged} canApply on={handlers} />)
    expect(screen.getByRole('button', { name: 'Keep original', exact: true })).toHaveFocus()
  })

  it('keeps focus and announces progress while the verdict request is pending', async () => {
    const handlers = handlersWithVerdict()
    let finish
    handlers.keep.mockReturnValue(new Promise(resolve => { finish = resolve }))
    render(<CardActions row={flagged} canApply on={handlers} />)
    const choice = within(openPrompt()).getByRole('button', { name: 'Verified', exact: true })
    fireEvent.click(choice)

    expect(choice).toHaveFocus()
    expect(choice).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('status')).toHaveTextContent('Saving decision…')
    fireEvent.click(choice)
    expect(handlers.keep).toHaveBeenCalledTimes(1)
    await act(async () => finish(false))
  })

  it('keeps Deep search next to Undo for a reference marked unverified', () => {
    const handlers = handlersWithVerdict()
    const ref = { user_verdict: { status: 'unverified', original: { status: 'warning' } } }
    render(<CardActions row={{ status: 'unverified', ref }} on={handlers} />)
    expect(screen.getByText('You kept the reference as cited and marked it unverified.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Deep search' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Undo decision' })).toBeEnabled()
  })

  it('shows progress while the decision is being undone', () => {
    const ref = { user_verdict: { status: 'verified', original: { status: 'error' } } }
    render(<CardActions row={{ status: 'verified', ref }} pending on={handlersWithVerdict()} />)
    expect(screen.getByRole('button', { name: 'Undoing…', exact: true })).toHaveAttribute('aria-disabled', 'true')
  })
})
