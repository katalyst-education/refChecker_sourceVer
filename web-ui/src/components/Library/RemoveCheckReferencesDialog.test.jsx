import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RemoveCheckReferencesDialog from './RemoveCheckReferencesDialog'

const api = vi.hoisted(() => ({ previewCheckLibraryRemoval: vi.fn(), removeCheckFromLibrary: vi.fn() }))
vi.mock('../../utils/api', () => api)
const preview = (data, etag = '"first-plan"') => ({ data, headers: { etag } })

beforeEach(() => vi.resetAllMocks())
afterEach(cleanup)

const open = () => {
  const props = { onClose: vi.fn(), onRemoved: vi.fn(), onStale: vi.fn() }
  render(<RemoveCheckReferencesDialog checkId={8} title="Fixture paper" {...props} />)
  const dialog = within(screen.getByRole('dialog', { name: 'Remove references from library' }))
  return { ...props, dialog, submit: () => dialog.getByRole('button', { name: 'Remove from library' }) }
}

const deferred = () => {
  let resolve, reject
  const promise = new Promise((onResolve, onReject) => { resolve = onResolve; reject = onReject })
  return { promise, resolve, reject }
}

describe('RemoveCheckReferencesDialog', () => {
  it.each([
    [{ removed: 12, kept: 4 }, '12 references will be removed. 4 stay because they were also seen in other checks; their “Seen” count goes down.'],
    [{ removed: 1, kept: 1 }, '1 reference will be removed. 1 stays because it was also seen in other checks; its “Seen” count goes down.'],
    [{ removed: 3, kept: 0 }, '3 references will be removed. None of them was seen in another check.'],
    [{ removed: 0, kept: 4 }, 'No reference will be removed. 4 stay because they were also seen in other checks; their “Seen” count goes down.'],
  ])('names what %o means before anything is removed', async (counts, text) => {
    api.previewCheckLibraryRemoval.mockResolvedValue(preview(counts))
    const { dialog, submit } = open()
    expect(submit()).toBeDisabled()
    expect(await dialog.findByText(text)).toBeInTheDocument()
    expect(dialog.getByText(/The check itself stays as it is/)).toBeInTheDocument()
    expect(api.previewCheckLibraryRemoval).toHaveBeenCalledWith(8)
    expect(submit()).toBeEnabled()
    expect(api.removeCheckFromLibrary).not.toHaveBeenCalled()
  })

  it('has nothing to confirm when the library has no reference of the check', async () => {
    api.previewCheckLibraryRemoval.mockResolvedValue(preview({ removed: 0, kept: 0 }))
    const { dialog, submit } = open()
    expect(await dialog.findByText('The library has no references from this check.')).toBeInTheDocument()
    expect(submit()).toBeDisabled()
  })

  it('reports what the server really removed', async () => {
    api.previewCheckLibraryRemoval.mockResolvedValue(preview({ removed: 12, kept: 4 }))
    api.removeCheckFromLibrary.mockResolvedValue({ data: { removed: 11, kept: 5 } })
    const { onRemoved, submit } = open()
    await waitFor(() => expect(submit()).toBeEnabled())
    fireEvent.click(submit())
    await waitFor(() => expect(onRemoved).toHaveBeenCalledWith(
      'Removed 11 references of “Fixture paper” from the reference library. 5 stay because they were also seen in other checks.'))
    expect(api.removeCheckFromLibrary).toHaveBeenCalledExactlyOnceWith(8, '"first-plan"')
  })

  it('keeps the dialog open and explains a refusal', async () => {
    api.previewCheckLibraryRemoval.mockResolvedValue(preview({ removed: 1, kept: 0 }))
    api.removeCheckFromLibrary.mockRejectedValue({ response: { data: { detail: 'Wait for the check to finish, then try again.' } } })
    const { dialog, onRemoved, onStale, submit } = open()
    await waitFor(() => expect(submit()).toBeEnabled())
    fireEvent.click(submit())
    expect(await dialog.findByRole('alert')).toHaveTextContent('Wait for the check to finish')
    expect(onRemoved).not.toHaveBeenCalled()
    expect(onStale).not.toHaveBeenCalled()
    expect(submit()).toBeEnabled()
  })

  it('does not offer a removal whose effect is unknown', async () => {
    api.previewCheckLibraryRemoval.mockRejectedValue(new Error('offline'))
    const { dialog, submit } = open()
    expect(await dialog.findByRole('alert')).toHaveTextContent('The library could not be read. Close this dialog and try again.')
    expect(submit()).toBeDisabled()
  })

  it.each([undefined, '', '*'])('does not confirm a preview without a usable ETag (%s)', async (etag) => {
    api.previewCheckLibraryRemoval.mockResolvedValue({ data: { removed: 1, kept: 0, etag: '"not-a-header"' }, headers: { etag } })
    const { dialog, submit } = open()
    expect(await dialog.findByRole('alert')).toHaveTextContent(/could not be confirmed/i)
    expect(submit()).toBeDisabled()
    fireEvent.submit(submit().form)
    expect(api.removeCheckFromLibrary).not.toHaveBeenCalled()
  })

  it('discards a stale plan and requires a separate confirmation of the new preview', async () => {
    const refreshedPreview = deferred()
    api.previewCheckLibraryRemoval.mockResolvedValueOnce(preview({ removed: 1, kept: 0 }))
      .mockReturnValueOnce(refreshedPreview.promise)
    api.removeCheckFromLibrary.mockRejectedValueOnce({ response: { status: 412 } })
      .mockResolvedValueOnce({ data: { removed: 0, kept: 2 } })
    const { dialog, onRemoved, onStale, submit } = open()
    await waitFor(() => expect(submit()).toBeEnabled())
    submit().focus()
    fireEvent.click(submit())

    expect(await dialog.findByRole('alert')).toHaveTextContent(/review the new preview/i)
    expect(dialog.getByRole('button', { name: 'Cancel' })).toHaveFocus()
    expect(onStale).toHaveBeenCalledOnce()
    expect(api.previewCheckLibraryRemoval.mock.calls).toEqual([[8], [8]])
    expect(submit()).toBeDisabled()
    expect(dialog.queryByText(/1 reference will be removed/)).not.toBeInTheDocument()
    fireEvent.submit(submit().form)
    await act(async () => { refreshedPreview.resolve(preview({ removed: 0, kept: 2 }, '"new-plan"')) })
    expect(dialog.getByText(/^No reference will be removed\. 2 stay/)).toBeInTheDocument()
    expect(submit()).toBeEnabled()
    expect(api.removeCheckFromLibrary.mock.calls).toEqual([[8, '"first-plan"']])
    expect(onRemoved).not.toHaveBeenCalled()

    fireEvent.click(submit())
    await waitFor(() => expect(onRemoved).toHaveBeenCalledTimes(1))
    expect(api.removeCheckFromLibrary.mock.calls).toEqual([[8, '"first-plan"'], [8, '"new-plan"']])
  })
})
