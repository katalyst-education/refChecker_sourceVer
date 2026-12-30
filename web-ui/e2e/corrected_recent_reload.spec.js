import { test, expect } from '@playwright/test';
import { openRecentCheck, recentCheckRow, showRecentChecks } from './helpers.js';

test('Recent checks shows an applied correction after reload without opening the detail', async ({ page }) => {
  const title = 'Correction reload fixture';
  const cited = { title: 'A cited work', authors: ['A. Author'], venue: 'Journal of Examples', year: 2020 };
  // The citation is printed as [36] even though it is the first row in this check.
  const identity = { ref_uid: 'r1', id: 1, index: 0, entry_number: 36 };
  const original = {
    ...cited, ...identity, cited_metadata: cited, status: 'warning', errors: [],
    warnings: [{ warning_type: 'year', cited_value: 2020, actual_value: 2022 }],
    corrected_reference: { year: 2022 },
  };
  const updatedCitation = { ...cited, year: 2022 };
  const corrected = {
    ...updatedCitation, ...identity, cited_metadata: updatedCitation,
    status: 'verified', errors: [], warnings: [], correction_applied: true,
  };
  let reference = original;
  let applyPayload;
  let detailReads = 0;
  const check = () => ({
    id: 40, paper_title: title, paper_source: 'reload.txt', source_type: 'file', status: 'completed',
    timestamp: '2026-12-11T12:00:00Z', total_refs: 1, processed_refs: 1, results: [reference],
  });

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/auth/me') return route.fulfill({ status: 401, json: { detail: 'Not authenticated' } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/settings/semantic-scholar') return route.fulfill({ json: { enabled: false } });
    if (path === '/api/health') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/api/check/40/retractions') return route.fulfill({ json: { pending: 0, results: [] } });
    if (path === '/api/history/40/reextract-errors') return route.fulfill({ json: { operations: [] } });
    if (path === '/api/history') return route.fulfill({ json: [check()] });
    if (path === '/api/history/40') {
      detailReads += 1;
      return route.fulfill({ json: check() });
    }
    if (path === '/api/history/40/references/uid:r1/verify' && request.method() === 'POST') {
      applyPayload = request.postDataJSON();
      if (applyPayload.apply_correction !== true) return route.fulfill({ status: 400, json: { detail: 'Expected correction' } });
      // Mock only persistence across requests; the real SQLite roundtrip is tested on the backend.
      reference = corrected;
      return route.fulfill({ json: { reference } });
    }
    return route.fulfill({ status: 404, json: { detail: 'Unhandled mock path', path } });
  });

  await page.goto('/');
  const row = recentCheckRow(page, title);
  await expect(row.getByRole('img', { name: '1 reference: 1 warning' })).toBeVisible();
  await openRecentCheck(page, title);
  await page.getByRole('region', { name: 'Document' }).getByRole('button', { name: /^\[36\] / }).click();
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Undo correction', exact: true })).toBeVisible();
  expect(applyPayload).toMatchObject({ apply_correction: true, expected_id: 1 });
  await showRecentChecks(page);

  detailReads = 0;
  await page.reload();
  await expect(row.getByRole('img', { name: '1 reference: 1 corrected' })).toBeVisible();
  await expect(row.locator('.sv-square')).toHaveAttribute('data-status', 'corrected');
  await expect(row.getByText('1 corrected by you', { exact: true })).toBeVisible();
  expect(detailReads).toBe(0);
});
