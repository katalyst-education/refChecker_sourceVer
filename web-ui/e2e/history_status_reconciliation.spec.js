import { test, expect } from '@playwright/test'
import { recentCheckRow } from './helpers.js'

const json = (status, body) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

// History entry shows in_progress, but detail reports completed. UI should reconcile to completed.
test('reconciles in-progress history with completed detail on load', async ({ page }) => {
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname

    if (path === '/api/auth/providers') return route.fulfill(json(200, { providers: [] }))
    if (path === '/api/auth/me') return route.fulfill(json(401, { detail: 'Not authenticated' }))
    if (path === '/api/llm-configs') return route.fulfill(json(200, []))
    if (path === '/api/settings/semantic-scholar') return route.fulfill(json(200, { enabled: false }))
    if (path === '/api/health') return route.fulfill(json(200, { status: 'ok' }))
    if (path === '/api/check/99/retractions') return route.fulfill(json(200, { pending: 0, results: [] }))

    if (path === '/api/history' && route.request().method() === 'GET') {
      return route.fulfill(json(200, [
        {
          id: 99,
          paper_title: 'Reconciled Paper',
          paper_source: 'http://example.com/reconciled',
          timestamp: '2024-05-01T12:00:00Z',
          total_refs: 14,
          errors_count: 1,
          warnings_count: 0,
          unverified_count: 0,
          status: 'in_progress',
          session_id: 'session-99',
          source_type: 'url',
        },
      ]))
    }

    if (path === '/api/history/99') {
      return route.fulfill(json(200, {
        id: 99,
        paper_title: 'Reconciled Paper',
        paper_source: 'http://example.com/reconciled',
        timestamp: '2024-05-01T12:00:00Z',
        total_refs: 14,
        errors_count: 1,
        warnings_count: 0,
        unverified_count: 0,
        status: 'completed',
        results: [],
      }))
    }

    return route.fulfill(json(404, { detail: 'Unhandled mock path', path }))
  })

  await page.goto('/')

  // The Recent-checks row replaced the history sidebar entry.
  const row = recentCheckRow(page, 'Reconciled Paper')

  // Should eventually flip from "Checking" to the completed result after reconciliation.
  // The detail has counters only (no references, no stored verified count), so
  // the row derives its counts like the Summary: 14 references minus the one
  // reported issue are verified. Before the fix the store kept 0 processed
  // references and the row showed "0 verified" with an empty strip.
  await expect(row.getByText('All good.')).toBeVisible({ timeout: 5000 })
  await expect(row.getByText('13 verified')).toBeVisible()
  await expect(row.getByRole('img', { name: '13 references: 13 verified' })).toBeVisible()
  await expect(row.getByText(/Checking|Finding references/)).toHaveCount(0)
})
