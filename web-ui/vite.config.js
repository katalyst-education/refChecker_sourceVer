import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const backendTarget = process.env.VITE_BACKEND_URL || 'http://127.0.0.1:8000'
// This computer only, as the proxy below opens the backend too. VITE_HOST=0.0.0.0 opens both to the network.
const devServerHost = process.env.VITE_HOST || '127.0.0.1'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // The end-to-end tests run two dev servers side by side and give each its own cache.
  cacheDir: process.env.VITE_CACHE_DIR || 'node_modules/.vite',
  server: {
    host: devServerHost,
    port: 5173,
    strictPort: false,
    proxy: {
      '/api': {
        target: backendTarget,
        // The backend compares the page's origin with the host it was asked for.
        changeOrigin: false,
        ws: true,
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.js',
    css: true,
    // A request that no test waits for can log its error while the worker closes. Sent to the
    // reporter, such a line fails the run although every test passed.
    disableConsoleIntercept: true,
    exclude: ['**/node_modules/**', '**/e2e/**'],
  },
})
