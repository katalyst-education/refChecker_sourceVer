import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { useDatabaseHealth } from './useDatabaseHealth'
import { useDatabaseHealthStore } from '../stores/useDatabaseHealthStore'
import { useAuthStore } from '../stores/useAuthStore'
import { useKeyStore } from '../stores/useKeyStore'
import { useSettingsStore } from '../stores/useSettingsStore'
import * as api from '../utils/api'

vi.mock('../utils/api', () => ({ checkDatabaseHealth: vi.fn() }))

const MINUTE = 60 * 1000
const response = () => ({ data: { providers: [{ provider: 'crossref', label: 'CrossRef', status: 'ok', enabled: true }], checked_at: new Date().toISOString() } })

async function settle() {
  await act(async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve() })
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  useDatabaseHealthStore.getState().invalidate()
  useAuthStore.setState({ user: null, isLoading: false, authRequired: false, multiuser: false })
  useKeyStore.setState({ keys: {} })
  useSettingsStore.setState({ settings: {} })
  api.checkDatabaseHealth.mockImplementation(() => Promise.resolve(response()))
})

afterEach(() => { vi.useRealTimers() })

// The server decides when the databases are probed (24-hour store); these
// requests only read its stored observation unless "Check again" forces one.
describe('reading the server’s stored database availability', () => {
  it('merges views that open within a minute into one request', async () => {
    const first = renderHook(() => useDatabaseHealth())
    await settle()
    first.unmount()
    vi.setSystemTime(Date.now() + 30 * 1000)
    renderHook(() => useDatabaseHealth())
    await settle()
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(1)
  })

  it('asks the server again every five minutes while a view is open', async () => {
    renderHook(() => useDatabaseHealth())
    await settle()
    await act(async () => { vi.advanceTimersByTime(4 * MINUTE) })
    await settle()
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(1)
    await act(async () => { vi.advanceTimersByTime(MINUTE + 15000) })
    await settle()
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(2)
    expect(api.checkDatabaseHealth).toHaveBeenLastCalledWith({ force: false })
  })

  it('asks the server again on returning to the window', async () => {
    renderHook(() => useDatabaseHealth())
    await settle()
    vi.setSystemTime(Date.now() + 2 * MINUTE)
    await act(async () => { window.dispatchEvent(new Event('focus')) })
    await settle()
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(2)
    expect(api.checkDatabaseHealth).toHaveBeenLastCalledWith({ force: false })
  })

  it('does not repeat a failed request on every clock tick', async () => {
    api.checkDatabaseHealth.mockImplementation(() => Promise.reject(new Error('offline')))
    renderHook(() => useDatabaseHealth())
    await settle()
    await act(async () => { vi.advanceTimersByTime(30 * MINUTE) })
    await settle()
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(1)
  })
})
