import { defineConfig, devices } from '@playwright/test';
import { randomBytes } from 'crypto';
import { mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import path from 'path';
import { fileURLToPath } from 'url';

/**
 * Playwright configuration for SourceVerifier Web UI E2E tests
 * @see https://playwright.dev/docs/test-configuration
 *
 * The tests never talk to the SourceVerifier instance you work with. Each run
 * starts its own servers on separate ports, and those servers keep their
 * database, settings and logs in a temporary folder that is deleted when the
 * run ends:
 *
 *   - a single-user backend, reached through a dedicated Vite dev server
 *     (the UI tests);
 *   - a multi-user backend with a placeholder GitHub login, with a Vite dev
 *     server of its own (auth.spec.js).
 *
 * The test backends cannot reach the internet: their outgoing requests are
 * sent to a proxy address where nothing listens, so no test queries a
 * literature database, an LLM or any other live service. The few tests that
 * need real scans are skipped unless the run is started with E2E_LIVE=1,
 * which lifts the block.
 *
 * The database is a file, not an SQLite ":memory:" database: the backend
 * opens a new connection for every operation and the seed script is a second
 * process, and an in-memory database is private to one connection.
 */
const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const python = process.env.E2E_PYTHON || 'python';

const APP_PORT = 5183;
const AUTH_APP_PORT = 5184;
// Windows can reserve the default pair. Allow an alternate base port for local runs.
const BACKEND_PORT = Number(process.env.E2E_BACKEND_PORT || 8011);
const AUTH_BACKEND_PORT = BACKEND_PORT + 1;

const liveRequests = process.env.E2E_LIVE === '1';
// Port 9 ("discard") has no listener, so every proxied request fails at once.
const DEAD_PROXY = 'http://127.0.0.1:9';
const offline = liveRequests ? {} : {
  HTTP_PROXY: DEAD_PROXY, HTTPS_PROXY: DEAD_PROXY, ALL_PROXY: DEAD_PROXY,
  http_proxy: DEAD_PROXY, https_proxy: DEAD_PROXY, all_proxy: DEAD_PROXY,
  NO_PROXY: '127.0.0.1,localhost', no_proxy: '127.0.0.1,localhost',
};

// The config is loaded once by the runner and again by every worker. Only the
// runner creates the folder (and removes it on exit); workers inherit it.
if (!process.env.REFCHECKER_E2E_DATA_ROOT) {
  const dataRoot = mkdtempSync(path.join(tmpdir(), 'refchecker-e2e-'));
  process.env.REFCHECKER_E2E_DATA_ROOT = dataRoot;
  process.env.REFCHECKER_E2E_JWT_SECRET = randomBytes(32).toString('hex');
  process.on('exit', () => {
    // The servers are stopped before the runner exits; retry while Windows
    // still releases their files.
    try {
      rmSync(dataRoot, { recursive: true, force: true, maxRetries: 20, retryDelay: 250 });
    } catch (error) {
      console.warn(`Could not delete the test data folder ${dataRoot}: ${error.message}`);
    }
  });
}
const dataRoot = process.env.REFCHECKER_E2E_DATA_ROOT;
const authDataDir = path.join(dataRoot, 'multi-user');
process.env.REFCHECKER_E2E_AUTH_DATA_DIR = authDataDir;
process.env.REFCHECKER_E2E_AUTH_URL = `http://127.0.0.1:${AUTH_BACKEND_PORT}`;
process.env.REFCHECKER_E2E_AUTH_APP_URL = `http://127.0.0.1:${AUTH_APP_PORT}`;

function backendEnv(name, extra) {
  return {
    ...process.env,
    REFCHECKER_DATA_DIR: path.join(dataRoot, name),
    REFCHECKER_LOG_DIR: path.join(dataRoot, name, 'logs'),
    JWT_SECRET_KEY: process.env.REFCHECKER_E2E_JWT_SECRET,
    // Values set here win over .env, so a login configured for real use
    // cannot leak into the tests.
    GOOGLE_CLIENT_ID: '',
    GOOGLE_CLIENT_SECRET: '',
    MS_CLIENT_ID: '',
    MS_CLIENT_SECRET: '',
    GITHUB_CLIENT_ID: '',
    GITHUB_CLIENT_SECRET: '',
    ...offline,
    ...extra,
  };
}

function viteServer(port, backendPort, cacheName) {
  return {
    command: `npx vite --host 127.0.0.1 --port ${port} --strictPort`,
    url: `http://127.0.0.1:${port}`,
    env: {
      ...process.env,
      VITE_BACKEND_URL: `http://127.0.0.1:${backendPort}`,
      // Separate dependency caches: two dev servers must not rebuild one cache.
      VITE_CACHE_DIR: `node_modules/.vite-${cacheName}`,
    },
    reuseExistingServer: false,
    timeout: 120 * 1000,
  };
}

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: 'html',

  use: {
    baseURL: `http://127.0.0.1:${APP_PORT}`,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },

  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
    {
      name: 'firefox',
      use: { ...devices['Desktop Firefox'] },
    },
    {
      name: 'webkit',
      use: { ...devices['Desktop Safari'] },
    },
  ],

  // reuseExistingServer stays false: a server that is already running on one
  // of these ports is not the throw-away one, so the run stops instead of
  // using it.
  webServer: [
    {
      command: `${python} run_webui.py --host 127.0.0.1 --port ${BACKEND_PORT}`,
      cwd: projectRoot,
      url: `http://127.0.0.1:${BACKEND_PORT}/api/health`,
      env: backendEnv('single-user', { REFCHECKER_MULTIUSER: 'false' }),
      reuseExistingServer: false,
      timeout: 120 * 1000,
    },
    {
      command: `${python} run_webui.py --host 127.0.0.1 --port ${AUTH_BACKEND_PORT}`,
      cwd: projectRoot,
      url: `http://127.0.0.1:${AUTH_BACKEND_PORT}/api/health`,
      env: backendEnv('multi-user', {
        REFCHECKER_MULTIUSER: 'true',
        GITHUB_CLIENT_ID: 'e2e-placeholder-client-id',
        GITHUB_CLIENT_SECRET: 'e2e-placeholder-client-secret',
      }),
      reuseExistingServer: false,
      timeout: 120 * 1000,
    },
    viteServer(APP_PORT, BACKEND_PORT, 'e2e'),
    viteServer(AUTH_APP_PORT, AUTH_BACKEND_PORT, 'e2e-auth'),
  ],
});
