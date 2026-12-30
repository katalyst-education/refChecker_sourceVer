import { test, expect } from '@playwright/test';
import { execFileSync } from 'child_process';
import path from 'path';

// The throw-away multi-user backend that playwright.config.js starts for
// this run. There is no fallback to a normal instance on purpose.
const BASE = process.env.REFCHECKER_E2E_AUTH_URL;
// The current frontend source, served by a dev server in front of that backend.
const APP = process.env.REFCHECKER_E2E_AUTH_APP_URL;
const AUTH_DATA_DIR = process.env.REFCHECKER_E2E_AUTH_DATA_DIR;
if (!BASE || !APP || !AUTH_DATA_DIR) {
  throw new Error('auth.spec.js needs the test servers from playwright.config.js');
}

// ---------------------------------------------------------------------------
// Helper: seed a test user and get a valid JWT token
// ---------------------------------------------------------------------------
function getTestUserToken() {
  const projectRoot = path.resolve(import.meta.dirname, '..', '..');
  const python = process.env.E2E_PYTHON || 'python';
  const result = execFileSync(python, ['web-ui/e2e/seed_test_user.py'], {
    cwd: projectRoot,
    encoding: 'utf-8',
    env: {
      ...process.env,
      REFCHECKER_E2E: '1',
      REFCHECKER_DATA_DIR: AUTH_DATA_DIR,
      JWT_SECRET_KEY: process.env.REFCHECKER_E2E_JWT_SECRET,
    },
  });
  return JSON.parse(result.trim());
}

// ---------------------------------------------------------------------------
// Helper: click "Continue with GitHub" and read the backend's redirect.
// The redirect is answered here with a blank page, so the browser never
// leaves for github.com.
// ---------------------------------------------------------------------------
async function clickGithubAndCaptureRedirect(page) {
  let captured = null;
  await page.route('**/api/auth/login/github', async (route) => {
    const response = await route.fetch({ maxRedirects: 0 });
    captured = { status: response.status(), location: response.headers()['location'] || '' };
    await route.fulfill({
      status: 200,
      contentType: 'text/html',
      body: '<title>OAuth redirect captured</title>',
    });
  });
  const githubBtn = page.getByRole('button', { name: /Continue with GitHub/i });
  await expect(githubBtn).toBeVisible({ timeout: 10000 });
  await githubBtn.click();
  await expect.poll(() => captured, { timeout: 10000 }).not.toBeNull();
  return captured;
}

// ---------------------------------------------------------------------------
// Unauthenticated UX tests
// ---------------------------------------------------------------------------
test.describe('Login page UX (unauthenticated) @backend', () => {

  test('shows a centered login card with logo, title, and subtitle', async ({ page }) => {
    await page.goto(APP);
    await expect(page.getByRole('heading', { name: 'SourceVerifier' })).toBeVisible();
    await expect(page.getByText('Sign in to check paper references')).toBeVisible();
    // Logo SVG is present
    await expect(page.locator('svg').first()).toBeVisible();
  });

  test('shows only the GitHub sign-in button (only provider configured)', async ({ page }) => {
    await page.goto(APP);
    const githubBtn = page.getByRole('button', { name: /Continue with GitHub/i });
    await expect(githubBtn).toBeVisible();
    // Google and Microsoft buttons should NOT be visible
    await expect(page.getByRole('button', { name: /Continue with Google/i })).not.toBeVisible();
    await expect(page.getByRole('button', { name: /Continue with Microsoft/i })).not.toBeVisible();
  });

  test('GitHub button contains the GitHub icon', async ({ page }) => {
    await page.goto(APP);
    const githubBtn = page.getByRole('button', { name: /Continue with GitHub/i });
    await expect(githubBtn).toBeVisible();
    const icon = githubBtn.locator('svg');
    await expect(icon).toBeVisible();
  });

  test('clicking GitHub button navigates to OAuth login endpoint', async ({ page }) => {
    await page.goto(APP);
    const redirect = await clickGithubAndCaptureRedirect(page);
    // Server returns 307 redirect to GitHub
    expect(redirect.status).toBe(307);
  });

  test('shows error banner when URL has auth_error param', async ({ page }) => {
    await page.goto(`${APP}/?auth_error=access_denied`);
    await expect(page.getByText(/Login failed/i)).toBeVisible();
  });

  test('auth_error is removed from the URL after display', async ({ page }) => {
    await page.goto(`${APP}/?auth_error=access_denied`);
    await expect(page.getByText(/Login failed/i)).toBeVisible();
    await page.waitForFunction(() => !window.location.search.includes('auth_error'));
    const url = new URL(page.url());
    expect(url.searchParams.has('auth_error')).toBeFalsy();
  });

  test('shows disclaimer text at the bottom of the card', async ({ page }) => {
    await page.goto(APP);
    await expect(
      page.getByText('By signing in you agree to use this service for research purposes')
    ).toBeVisible();
  });

  test('clicking GitHub triggers redirect to GitHub OAuth', async ({ page }) => {
    await page.goto(APP);
    const redirect = await clickGithubAndCaptureRedirect(page);
    expect(redirect.status).toBe(307);
    expect(redirect.location).toContain('github.com/login/oauth/authorize');
    expect(redirect.location).toContain('client_id=');
  });
});

// ---------------------------------------------------------------------------
// Authenticated UX tests — inject a valid JWT cookie
// ---------------------------------------------------------------------------
test.describe('Authenticated UX @backend', () => {
  let token;

  test.beforeAll(() => {
    const result = getTestUserToken();
    token = result.token;
  });

  test.beforeEach(async ({ context }) => {
    await context.addCookies([{
      name: 'rc_auth',
      value: token,
      domain: new URL(BASE).hostname,
      path: '/',
      httpOnly: true,
      sameSite: 'Lax',
    }]);
  });

  test('authenticated user sees the main app, not the login page', async ({ page }) => {
    await page.goto(APP);
    // Should NOT see the login page
    await expect(page.getByText('Sign in to check paper references')).not.toBeVisible();
    // Should see the main app header with SourceVerifier title
    await expect(page.locator('header').getByText('SourceVerifier')).toBeVisible();
  });

  test('header shows the user menu button', async ({ page }) => {
    await page.goto(APP);
    const userMenuBtn = page.getByRole('button', { name: /user menu/i });
    await expect(userMenuBtn).toBeVisible();
  });

  test('user menu shows user info and sign-out button', async ({ page }) => {
    await page.goto(APP);
    const userMenuBtn = page.getByRole('button', { name: /user menu/i });
    await userMenuBtn.click();
    // Should show user name and email
    await expect(page.getByText('Playwright Test User')).toBeVisible();
    await expect(page.getByText('playwright@test.local')).toBeVisible();
    // Provider badge
    await expect(page.getByText(/via github/i)).toBeVisible();
    // Sign out button
    await expect(page.getByRole('button', { name: /sign out/i })).toBeVisible();
  });

  test('clicking sign out returns to login page', async ({ page }) => {
    await page.goto(APP);
    const userMenuBtn = page.getByRole('button', { name: /user menu/i });
    await userMenuBtn.click();
    const signOutBtn = page.getByRole('button', { name: /sign out/i });
    await signOutBtn.click();
    // Should be back on the login page
    await expect(page.getByText('Sign in to check paper references')).toBeVisible({ timeout: 5000 });
  });

  test('main app has a sidebar and header', async ({ page }) => {
    await page.goto(APP);
    await expect(page.locator('header')).toBeVisible();
    const appContainer = page.locator('div.flex.h-screen');
    await expect(appContainer).toBeVisible();
  });

  test('LLM selection is reachable in Settings', async ({ page }) => {
    // The LLM selector moved from the header into the Settings panel.
    await page.goto(APP);
    await page.locator('aside.sidebar-desktop').getByRole('button', { name: 'Settings' }).click();
    await expect(page.getByRole('navigation', { name: 'Settings sections' }).getByRole('button', { name: 'Language models', exact: true })).toBeVisible();
  });

  test('header contains a GitHub repo link', async ({ page }) => {
    await page.goto(APP);
    const githubLink = page.locator('header a[href*="github.com/markrussinovich/refchecker"]');
    await expect(githubLink).toBeVisible();
  });
});

// ---------------------------------------------------------------------------
// API auth enforcement tests
// ---------------------------------------------------------------------------
test.describe('API auth enforcement @backend', () => {

  test('/api/auth/providers returns github', async ({ request }) => {
    const res = await request.get(`${BASE}/api/auth/providers`);
    expect(res.ok()).toBeTruthy();
    const body = await res.json();
    expect(body.providers).toContain('github');
  });

  test('/api/auth/login/github redirects to GitHub OAuth URL', async ({ request }) => {
    const res = await request.get(`${BASE}/api/auth/login/github`, {
      maxRedirects: 0,
    });
    expect(res.status()).toBe(307);
    const location = res.headers()['location'];
    expect(location).toContain('github.com/login/oauth/authorize');
    expect(location).toContain('client_id=');
  });

  test('/api/auth/me returns 401 unauthenticated', async ({ request }) => {
    const res = await request.get(`${BASE}/api/auth/me`);
    expect(res.status()).toBe(401);
  });

  test('/api/check returns 401 unauthenticated', async ({ request }) => {
    const res = await request.post(`${BASE}/api/check`, {
      data: { paper_source: '1706.03762' },
    });
    expect(res.status()).toBe(401);
  });

  test('/api/history returns 401 unauthenticated', async ({ request }) => {
    const res = await request.get(`${BASE}/api/history`);
    expect(res.status()).toBe(401);
  });

  test('WebSocket rejects unauthenticated connection', async ({ page }) => {
    await page.goto(APP);
    const result = await page.evaluate(async (host) => {
      return new Promise((resolve) => {
        const ws = new WebSocket(`ws://${host}/api/ws/test-session`);
        ws.onclose = (e) => resolve({ closed: true, code: e.code });
        ws.onerror = () => resolve({ closed: true, code: 'error' });
        setTimeout(() => resolve({ closed: false, code: 'timeout' }), 5000);
      });
    }, new URL(BASE).host);
    expect(result.closed).toBe(true);
  });

  test('OAuth callback with error redirects with auth_error', async ({ request }) => {
    const res = await request.get(`${BASE}/api/auth/callback/github?error=access_denied`, {
      maxRedirects: 0,
    });
    expect(res.status()).toBe(307);
    expect(res.headers()['location']).toContain('auth_error=access_denied');
  });

  test('OAuth callback with invalid state redirects with auth_error', async ({ request }) => {
    const res = await request.get(
      `${BASE}/api/auth/callback/github?code=fake&state=invalid`,
      { maxRedirects: 0 },
    );
    expect(res.status()).toBe(307);
    expect(res.headers()['location']).toContain('auth_error=');
  });

  test('logout requires a login', async ({ request }) => {
    const res = await request.post(`${BASE}/api/auth/logout`);
    expect(res.status()).toBe(401);
  });

  test('logout endpoint clears the auth cookie', async ({ request }) => {
    const { token } = getTestUserToken();
    const res = await request.post(`${BASE}/api/auth/logout`, {
      headers: { Cookie: `rc_auth=${token}` },
    });
    expect(res.ok()).toBeTruthy();
    expect(res.headers()['set-cookie'] || '').toContain('rc_auth');
  });
});
