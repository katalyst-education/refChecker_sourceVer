import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RemoveCheckReferencesDialog from './RemoveCheckReferencesDialog'

const api = vi.hoisted(() => ({ previewCheckLibraryRemoval: vi.fn(), removeCheckFromLibrary: vi.fn() }))
vi.mock('../../utils/api', () => api)

beforeEach(() => vi.resetAllMocks())
afterEach(cleanup)

const open = () => {
  const props = { onClose: vi.fn(), onRemoved: vi.fn() }
  render(<RemoveCheckReferencesDialog checkId={8} title="Fixture paper" {...props} />)
  const dialog = within(screen.getByRole('dialog', { name: 'Remove references from library' }))
  return { ...props, dialog, submit: () => dialog.getByRole('button', { name: 'Remove from library' }) }
}

describe('RemoveCheckReferencesDialog', () => {
  it.each([
    [{ removed: 12, kept: 4 }, '12 references will be removed. 4 stay because they were also seen in other checks; their “Seen” count goes down.'],
    [{ removed: 1, kept: 1 }, '1 reference will be removed. 1 stays because it was also seen in other checks; its “Seen” count goes down.'],
    [{ removed: 3, kept: 0 }, '3 references will be removed. None of them was seen in another check.'],
    [{ removed: 0, kept: 4 }, 'No reference will be removed. 4 stay because they were also seen in other checks; their “Seen” count goes down.'],
  ])('names what %o means before anything is removed', async (counts, text) => {
    api.previewCheckLibraryRemoval.mockResolvedValue({ data: counts })
    const { dialog, submit } = open()
    expect(submit()).toBeDisabled()
    expect(await dialog.findByText(text)).toBeInTheDocument()
    expect(dialog.getByText(/The check itself stays as it is/)).toBeInTheDocument()
    expect(api.previewCheckLibraryRemoval).toHaveBeenCalledWith(8)
    expect(submit()).toBeEnabled()
    expect(api.removeCheckFromLibrary).not.toHaveBeenCalled()
  })

  it('has nothing to confirm when the library has no reference of the check', async () => {
    api.previewCheckLibraryRemoval.mockResolvedValue({ data: { removed: 0, kept: 0 } })
    const { dialog, submit } = open()
    expect(await dialog.findByText('The library has no references from this check.')).toBeInTheDocument()
    expect(submit()).toBeDisabled()
  })

  it('reports what the server really removed', async () => {
    api.previewCheckLibraryRemoval.mockResolvedValue({ data: { removed: 12, kept: 4 } })
    api.removeCheckFromLibrary.mockResolvedValue({ data: { removed: 11, kept: 5 } })
    const { onRemoved, submit } = open()
    await waitFor(() => expect(submit()).toBeEnabled())
    fireEvent.click(submit())
    await waitFor(() => expect(onRemoved).toHaveBeenCalledWith(
      'Removed 11 references of “Fixture paper” from the reference library. 5 stay because they were also seen in other checks.'))
    expect(api.removeCheckFromLibrary).toHaveBeenCalledExactlyOnceWith(8)
  })

  it('keeps the dialog open and explains a refusal', async () => {
    api.previewCheckLibraryRemoval.mockResolvedValue({ data: { removed: 1, kept: 0 } })
    api.removeCheckFromLibrary.mockRejectedValue({ response: { data: { detail: 'Wait for the check to finish, then try again.' } } })
    const { dialog, onRemoved, submit } = open()
    await waitFor(() => expect(submit()).toBeEnabled())
    fireEvent.click(submit())
    expect(await dialog.findByRole('alert')).toHaveTextContent('Wait for the check to finish')
    expect(onRemoved).not.toHaveBeenCalled()
    expect(submit()).toBeEnabled()
  })

  it('does not offer a removal whose effect is unknown', async () => {
    api.previewCheckLibraryRemoval.mockRejectedValue(new Error('offline'))
    const { dialog, submit } = open()
    expect(await dialog.findByRole('alert')).toHaveTextContent('The library could not be read. Close this dialog and try again.')
    expect(submit()).toBeDisabled()
  })
})
