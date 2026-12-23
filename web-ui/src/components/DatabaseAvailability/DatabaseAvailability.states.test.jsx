import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DatabaseAvailabilityHeader } from './DatabaseAvailability'
import { useDatabaseHealthStore } from '../../stores/useDatabaseHealthStore'
import { useAuthStore } from '../../stores/useAuthStore'
import { useKeyStore } from '../../stores/useKeyStore'
import { useSettingsStore } from '../../stores/useSettingsStore'
import * as api from '../../utils/api'

// Only the health request is mocked; the real hook and store derive the
// trigger state, so "Check failed" is reached the same way as in the app
// (e.g. a 405 from a read-only instance).
vi.mock('../../utils/api', () => ({ checkDatabaseHealth: vi.fn() }))

const ok = { provider: 'crossref', label: 'CrossRef', status: 'ok', enabled: true }
const snapshot = { data: { providers: [ok], checked_at: new Date().toISOString() } }
const methodNotAllowed = Object.assign(new Error('Request failed with status code 405'), {
  response: { status: 405, data: { detail: 'QA sandbox: writes are disabled' } },
})

const STATES = {
  ok: { label: 'Available', arrange: () => api.checkDatabaseHealth.mockResolvedValue(snapshot), summary: '1 of 1 active source available' },
  checking: { label: 'Checking…', arrange: () => api.checkDatabaseHealth.mockReturnValue(new Promise(() => {})), summary: 'Checking databases…' },
  failed: { label: 'Check failed', arrange: () => api.checkDatabaseHealth.mockRejectedValue(methodNotAllowed), summary: 'Availability refresh failed' },
}

async function renderIn(state) {
  STATES[state].arrange()
  render(<DatabaseAvailabilityHeader />)
  // Waits until the mocked request has settled into the expected trigger state,
  // then lets the store finish its promise chain (one macrotask flushes all
  // microtasks, independent of the chain length) so a retry is not de-duplicated.
  const trigger = await screen.findByRole('button', { name: 'Databases · ' + STATES[state].label })
  await act(() => new Promise(resolve => setTimeout(resolve, 0)))
  return trigger
}

beforeEach(() => {
  vi.clearAllMocks()
  useDatabaseHealthStore.getState().invalidate()
  useAuthStore.setState({ user: null, isLoading: false, authRequired: false, multiuser: false })
  useKeyStore.setState({ keys: {} })
  useSettingsStore.setState({ settings: {} })
})

describe('B8: the Databases pill opens its drawer in every state', () => {
  it.each(Object.keys(STATES))('opens and closes the drawer from the pill when %s', async (state) => {
    const trigger = await renderIn(state)
    expect(trigger).toHaveAttribute('aria-haspopup', 'dialog')
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    expect(trigger.lastElementChild.tagName.toLowerCase()).toBe('svg') // the trailing chevron promises a panel

    fireEvent.click(trigger)
    const drawer = screen.getByRole('dialog', { name: 'Database availability' })
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(within(drawer).getByText(STATES[state].summary)).toBeVisible()
    expect(within(drawer).getByRole('button', { name: 'Close database availability' })).toHaveFocus()

    fireEvent.keyDown(document.activeElement, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    expect(trigger).toHaveFocus()
  })

  it('explains a failed check in the drawer and retries from it', async () => {
    const trigger = await renderIn('failed')
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(1)
    fireEvent.click(trigger)
    const drawer = screen.getByRole('dialog', { name: 'Database availability' })
    expect(within(drawer).getByText('Database availability could not be checked. Verification can continue.')).toBeVisible()

    api.checkDatabaseHealth.mockResolvedValue(snapshot)
    fireEvent.click(within(drawer).getByRole('button', { name: /Check again/ }))
    // The store issues the request in a microtask after the click.
    await waitFor(() => expect(api.checkDatabaseHealth).toHaveBeenLastCalledWith({ force: true }))
    expect(await within(drawer).findByText('1 of 1 active source available')).toBeVisible()
    expect(trigger).toHaveAccessibleName('Databases · Available')
  })

  it('keeps the explanation when the retry fails again', async () => {
    const trigger = await renderIn('failed')
    fireEvent.click(trigger)
    const drawer = screen.getByRole('dialog', { name: 'Database availability' })
    const again = within(drawer).getByRole('button', { name: /Check again/ })
    fireEvent.click(again)
    await waitFor(() => expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(2))
    expect(await within(drawer).findByText('Availability refresh failed')).toBeVisible()
    expect(within(drawer).getByText(/could not be checked/)).toBeVisible()
    expect(trigger).toHaveAccessibleName('Databases · Check failed')
    expect(again).not.toHaveAttribute('aria-busy')
  })

  it('keeps keyboard focus inside the drawer opened from a failed pill', async () => {
    fireEvent.click(await renderIn('failed'))
    const drawer = screen.getByRole('dialog', { name: 'Database availability' })
    const close = within(drawer).getByRole('button', { name: 'Close database availability' })
    const again = within(drawer).getByRole('button', { name: /Check again/ })
    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true })
    expect(again).toHaveFocus()
    fireEvent.keyDown(again, { key: 'Tab' })
    expect(close).toHaveFocus()
  })

  it('does not start a second probe from the drawer while checking', async () => {
    const trigger = await renderIn('checking')
    // Observe the drawer's own guard, not only the store's request de-duplication.
    const original = useDatabaseHealthStore.getState().refresh
    const refresh = vi.fn(original)
    useDatabaseHealthStore.setState({ refresh })
    try {
      fireEvent.click(trigger)
      const again = within(screen.getByRole('dialog')).getByRole('button', { name: /Check again/ })
      expect(again).toHaveAttribute('aria-disabled', 'true')
      fireEvent.click(again)
      expect(refresh).not.toHaveBeenCalled()
      expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(1)
    } finally {
      useDatabaseHealthStore.setState({ refresh: original })
    }
  })
})
