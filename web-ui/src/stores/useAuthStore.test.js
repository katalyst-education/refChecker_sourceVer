import { describe, it, expect, beforeEach, vi } from 'vitest'
import { renderHook, act } from '@testing-library/react'

// Mock window.location for redirect tests
Object.defineProperty(window, 'location', {
  value: { href: '', pathname: '/', search: '', hash: '' },
  writable: true,
})

// Mock history.replaceState
window.history.replaceState = vi.fn()

// Mock the api module
vi.mock('../utils/api', () => ({
  getAuthProviders: vi.fn(() => Promise.resolve({ data: { providers: ['google', 'github'] } })),
  getAuthMe: vi.fn(() => Promise.resolve({ data: { user: { id: 1, email: 'test@example.com', name: 'Test User', avatar_url: null, provider: 'google' } } })),
  authLogout: vi.fn(() => Promise.resolve({})),
  setAuthToken: vi.fn(),
}))

describe('useAuthStore', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.resetAllMocks()
    sessionStorage.clear()
    window.location.href = ''
    window.location.pathname = '/'
    window.location.search = ''
    window.location.hash = ''
  })

  it('should initialize with isLoading true', async () => {
    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())
    expect(result.current.isLoading).toBe(true)
  })

  it('should populate providers and user when already logged in', async () => {
    const { getAuthProviders, getAuthMe } = await import('../utils/api')
    getAuthProviders.mockResolvedValueOnce({ data: { providers: ['google', 'github'] } })
    getAuthMe.mockResolvedValueOnce({ data: { user: { id: 1, email: 'test@example.com', name: 'Test User' } } })

    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    await act(async () => {
      await result.current.init()
    })

    expect(result.current.providers).toEqual(['google', 'github'])
    expect(result.current.user).not.toBeNull()
    expect(result.current.user.email).toBe('test@example.com')
    expect(result.current.isLoading).toBe(false)
  })

  it('should set user to null when not logged in (401 from /auth/me)', async () => {
    const { getAuthProviders, getAuthMe } = await import('../utils/api')
    getAuthProviders.mockResolvedValueOnce({ data: { providers: ['google', 'github'] } })
    getAuthMe.mockRejectedValueOnce({ response: { status: 401 } })

    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    await act(async () => {
      await result.current.init()
    })

    expect(result.current.providers).toEqual(['google', 'github'])
    expect(result.current.user).toBeNull()
    expect(result.current.isLoading).toBe(false)
  })

  it('should set empty providers when server returns none', async () => {
    const { getAuthProviders, getAuthMe } = await import('../utils/api')
    getAuthProviders.mockResolvedValueOnce({ data: { providers: [] } })
    getAuthMe.mockRejectedValueOnce({ response: { status: 401 } })

    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    await act(async () => {
      await result.current.init()
    })

    expect(result.current.providers).toEqual([])
    expect(result.current.user).toBeNull()
    expect(result.current.isLoading).toBe(false)
    expect(result.current.localModeConfirmed).toBe(true)
  })

  it('does not confirm local mode if the providers request fails', async () => {
    const { getAuthProviders } = await import('../utils/api')
    getAuthProviders.mockRejectedValueOnce(new Error('offline'))
    const { useAuthStore } = await import('./useAuthStore')
    useAuthStore.setState({ localModeConfirmed: true })

    await useAuthStore.getState().init()

    expect(useAuthStore.getState().localModeConfirmed).toBe(false)
  })

  it('should handle auth_error in URL', async () => {
    window.location.pathname = '/check/52'
    window.location.search = '?auth_error=access_denied&keep=yes'
    window.location.hash = '#anchor'
    const { getAuthProviders, getAuthMe } = await import('../utils/api')
    getAuthProviders.mockResolvedValueOnce({ data: { providers: ['github'], multiuser: true } })
    getAuthMe.mockRejectedValueOnce({ response: { status: 401 } })

    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    await act(async () => {
      await result.current.init()
    })

    expect(result.current.error).toContain('access_denied')
    expect(result.current.isLoading).toBe(false)
    expect(window.history.replaceState).toHaveBeenCalledWith(window.history.state, '', '/check/52?keep=yes#anchor')
    // The error is shown on the login page, so the login must still be required.
    expect(result.current.authRequired).toBe(true)
    expect(result.current.providers).toEqual(['github'])
  })

  it('should clear user state on logout', async () => {
    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    await act(async () => {
      useAuthStore.setState({ user: { id: 1, email: 'x@y.com' } })
    })

    await act(async () => {
      await result.current.logout()
    })

    expect(result.current.user).toBeNull()
  })

  it('loginWithGoogle should redirect to /api/auth/login/google', async () => {
    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    act(() => {
      result.current.loginWithGoogle()
    })

    expect(window.location.href).toBe('/api/auth/login/google')
  })

  it('loginWithGithub should redirect to /api/auth/login/github', async () => {
    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    act(() => {
      result.current.loginWithGithub()
    })

    expect(window.location.href).toBe('/api/auth/login/github')
  })

  it('restores a known shell deep link after OAuth returns to the root', async () => {
    const { useAuthStore } = await import('./useAuthStore')
    window.location.pathname = '/library'
    window.location.search = '?keep=yes'
    window.location.hash = '#anchor'
    useAuthStore.getState().loginWithGithub()
    expect(sessionStorage.getItem('refchecker-check-return-path')).toBe('/library?keep=yes#anchor')
    window.location.pathname = '/'
    window.location.search = ''
    window.location.hash = ''
    await useAuthStore.getState().init()
    expect(useAuthStore.getState().user).not.toBeNull()
    expect(window.history.replaceState).toHaveBeenCalledWith(window.history.state, '', '/library?keep=yes#anchor')
  })

  it('loginWithMicrosoft should redirect to /api/auth/login/microsoft', async () => {
    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    act(() => {
      result.current.loginWithMicrosoft()
    })

    expect(window.location.href).toBe('/api/auth/login/microsoft')
  })

  it('auth:unauthorized event should clear user', async () => {
    const { useAuthStore } = await import('./useAuthStore')
    const { result } = renderHook(() => useAuthStore())

    await act(async () => {
      useAuthStore.setState({ user: { id: 1, email: 'x@y.com' } })
    })

    await act(async () => {
      window.dispatchEvent(new CustomEvent('auth:unauthorized'))
    })

    expect(result.current.user).toBeNull()
  })
})
