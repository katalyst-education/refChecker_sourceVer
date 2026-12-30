import { test, expect } from '@playwright/test';
import { openRecentCheck } from './helpers.js';

const title = 'Synthetic live database progress';
const session = 'synthetic-scan-40';
const placeholders = [
  { index: 1, entry_number: 7, ref_uid: 'first', title: 'Duplicate Synthetic Reference', authors: ['A. Example'], year: 2020, status: 'pending' },
  { index: 2, entry_number: 7, ref_uid: 'second', title: 'Duplicate Synthetic Reference', authors: ['A. Example'], year: 2020, status: 'pending' },
];

test('isolates duplicate labels, restores live counts on reconnect, and loads old checks without telemetry', async ({ page }) => {
  const sockets = [];
  let status = 'in_progress';
  const checked = { ...placeholders[1], status: 'verified', errors: [], warnings: [] };
  const checkedFirst = { ...placeholders[0], status: 'verified', errors: [], warnings: [] };
  let persisted = [];
  await page.routeWebSocket('**/api/ws/' + session, socket => sockets.push(socket));
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const check = { id: 40, paper_title: title, source_type: 'text', timestamp: new Date().toISOString(),
      total_refs: 2, processed_refs: status === 'completed' ? 2 : 0,
      results: persisted,
      session_id: status === 'in_progress' ? session : null, status };
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/history') return route.fulfill({ json: [check] });
    if (path === '/api/history/40') return route.fulfill({ json: check });
    return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
  });
  const frame = (type, data) => sockets.at(-1).send(JSON.stringify({ type, check_id: 40, ...data }));
  const progress = (sequence, done, total) => frame('reference_database_progress', {
    sequence, references: [{ ref_uid: 'second', done, total }],
  });
  await page.goto('/');
  await openRecentCheck(page, title);
  await expect.poll(() => sockets.length).toBe(1);
  const paper = page.getByRole('region', { name: 'Document' });
  const first = paper.locator('[data-ref-id="uid:first"]');
  const second = paper.locator('[data-ref-id="uid:second"]');
  await expect(second).toHaveCount(0);
  frame('references_extracted', { total_refs: 2, references: placeholders });
  await expect(second.getByRole('button')).toBeVisible();
  frame('checking_reference', { index: 2 });
  progress(1, 0, 2);
  await expect(second.getByRole('button')).toHaveAccessibleDescription(/0\/2 observed/);
  await expect(first.getByText('Checking databases', { exact: false })).toHaveCount(0);
  await expect(second.locator('[aria-live]')).toHaveCount(0);

  await sockets[0].close({ code: 1001 });
  await expect.poll(() => sockets.length).toBe(2);
  progress(3, 1, 3);
  progress(2, 1, 2); // obsolete frame on a reconnected socket
  await expect(second.getByRole('button')).toHaveAccessibleDescription(/1\/3 observed/);

  frame('reference_result', checked); // B finished before A.
  persisted = [checked];
  await expect(second.getByRole('button')).toHaveAccessibleDescription(/Verified/);
  await page.reload();
  await expect(page).toHaveURL('/check/40');
  await expect.poll(() => sockets.length).toBe(3);
  await expect(second.getByRole('button')).toHaveAccessibleDescription(/Verified/);
  await expect(first).toHaveCount(0);
  frame('scan_reference_snapshot', { references: [{ ...placeholders[0], status: 'checking' }, checked] });
  await expect(first.getByRole('button')).toHaveAccessibleDescription(/Checking…/);
  frame('reference_result', checkedFirst);
  progress(5, 3, 3); // delayed B telemetry cannot replace its finished verdict
  await expect(first.getByRole('button')).toHaveAccessibleDescription(/Verified/);
  await expect(second.getByRole('button')).toHaveAccessibleDescription(/Verified/);
  await expect(second.getByText('Checking databases', { exact: false })).toHaveCount(0);
  status = 'completed';
  persisted = [checkedFirst, checked];
  frame('completed', { total_refs: 2, processed_refs: 2, refs_verified: 2 });
  await page.reload();
  await expect(page).toHaveURL('/check/40');
  await expect(second.getByRole('button')).toHaveAccessibleDescription(/Verified/);
  await expect(paper.getByText('Checking databases', { exact: false })).toHaveCount(0);
});
