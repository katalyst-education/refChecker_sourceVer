import { create } from 'zustand'
import { logger } from '../utils/logger'
import * as api from '../utils/api'
import { useKeyStore } from './useKeyStore'
import { appPageFromPath } from '../utils/checkRoute'

const APP_RETURN_PATH = 'refchecker-check-return-path'

function redirectToLogin(provider) {
  const { pathname, search, hash } = window.location
  // Keep the address in this tab, not in the provider URL or OAuth state.
  try {
    if (pathname !== '/' && appPageFromPath(pathname) !== 'not-found') sessionStorage.setItem(APP_RETURN_PATH, pathname + search + hash)
    else sessionStorage.removeItem(APP_RETURN_PATH)
  } catch { /* sign-in still works if browser storage is disabled */ }
  logger.info('AuthStore', 'Redirecting to OAuth provider', provider)
  window.location.href = '/api/auth/login/' + provider
}

function restoreAppReturnPath() {
  let target
  try {
    target = sessionStorage.getItem(APP_RETURN_PATH)
    sessionStorage.removeItem(APP_RETURN_PATH)
  } catch { return }
  // Only a known local app path is valid; never override another explicit URL.
  if (window.location.pathname === '/' && target && appPageFromPath(target.split(/[?#]/, 1)[0]) !== 'not-found') {
    window.history.replaceState(window.history.state, '', target)
  }
}

/**
 * Store for cookie-based authentication state.
 *
 * Auth is always required. The rc_auth HttpOnly cookie is managed by the
 * server and sent automatically by the browser on every request.
 *
 * On init:
 *  1. Fetches /api/auth/providers to discover available OAuth providers.
 *  2. Calls /api/auth/me — if the cookie is valid, user is populated.
 *     A 401 means the user is not logged in (not an error).
 *  3. Checks for ?auth_error= in the URL (set by failed OAuth callbacks).
 *
 * Login helpers redirect the browser to the OAuth provider URL.
 * After OAuth completes, the server sets the cookie and redirects to /.
 */
export const useAuthStore = create((set, get) => {
  // Listen for 401 events dispatched by the api response interceptor
  if (typeof window !== 'undefined') {
    window.addEventListener('auth:unauthorized', () => {
      logger.warn('AuthStore', 'Received auth:unauthorized event, clearing user')
      set({ user: null })
    })
  }

  return {
    // ------- State -------
    providers: [],    // ['google', 'github', 'microsoft', ...]
    user: null,       // { id, email, name, avatar_url, provider, is_admin }
    authRequired: false, // true when OAuth providers are configured
    localModeConfirmed: false, // true only when the server reports no auth providers
    multiuser: false, // true when server is in multi-user mode
    isLoading: true,  // true while bootstrapping
    error: null,

    // ------- Init -------

    init: async () => {
      logger.info('AuthStore', 'Initialising auth...')
      set({ isLoading: true, localModeConfirmed: false })

      // Check for OAuth error in URL
      const urlParams = new URLSearchParams(window.location.search)
      const callbackError = urlParams.get('auth_error')
      // A failed login is reported on the login page. Initialisation goes on,
      // because that page is only shown once the configured providers are known.
      // The message is kept across a second init() (React StrictMode runs the
      // start-up effect twice in development, and the first run has already
      // removed auth_error from the address); it is cleared once a user is
      // signed in.
      const error = callbackError ? `Login failed: ${callbackError}` : get().error
      if (error) set({ error })
      if (callbackError) {
        logger.warn('AuthStore', `OAuth error: ${callbackError}`)
        urlParams.delete('auth_error')
        const search = urlParams.size ? '?' + urlParams.toString() : ''
        window.history.replaceState(window.history.state, '', window.location.pathname + search + window.location.hash)
        restoreAppReturnPath()
      }

      try {
        const provResp = await api.getAuthProviders()
        const reportedProviders = provResp.data.providers
        const providers = reportedProviders || []
        const multiuser = provResp.data.multiuser || false
        logger.info('AuthStore', `Providers: ${providers}, multiuser: ${multiuser}`)

        // No OAuth providers configured → single-user mode, skip auth
        if (providers.length === 0) {
          logger.info('AuthStore', 'No providers configured — single-user mode')
          set({
            providers: [], authRequired: false, localModeConfirmed: Array.isArray(reportedProviders),
            multiuser, user: null, isLoading: false, error,
          })
          return
        }

        try {
          const meResp = await api.getAuthMe()
          const user = meResp.data.user || null
          if (user) restoreAppReturnPath()
          set({ providers, authRequired: true, multiuser, user, isLoading: false, error: user ? null : error })
          if (user) logger.info('AuthStore', `Authenticated as ${user.email || user.name}`)
        } catch (_) {
          // 401 means not logged in — that's fine
          set({ providers, authRequired: true, multiuser, user: null, isLoading: false, error })
        }
      } catch (err) {
        // If providers endpoint fails (500, network error, etc.) → assume single-user mode
        logger.warn('AuthStore', 'Providers fetch failed — falling back to single-user mode', err)
        set({ providers: [], authRequired: false, multiuser: false, user: null, isLoading: false, error })
      }
    },

    // ------- OAuth login redirects -------

    loginWithGoogle: () => redirectToLogin('google'),
    loginWithGithub: () => redirectToLogin('github'),
    loginWithMicrosoft: () => redirectToLogin('microsoft'),

    // ------- Logout -------

    logout: async () => {
      try {
        await api.authLogout()
      } catch (_) { /* ignore server-side logout errors */ }
      useKeyStore.getState().clearAll()
      set({ user: null })
      logger.info('AuthStore', 'Logged out')
    },
  }
})
