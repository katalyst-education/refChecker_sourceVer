import { expect, test } from '@playwright/test';
import { openRecentCheck, showRecentChecks } from './helpers.js';

const text = '[1] A. Example. Synthetic bibliography, 2020.';
const session = 'synthetic-start-42';
const saved = { id: 7, paper_title: 'Previously saved paper', status: 'completed', total_refs: 0, results: [] };
const started = { id: 42, paper_title: 'Pasted text', status: 'in_progress', total_refs: 0, results: [], session_id: session };

async function mockApi(page, start) {
  const sockets = [];
  await page.routeWebSocket('**/api/ws/**', socket => sockets.push(socket));
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/history') return route.fulfill({ json: [saved] });
    if (path === '/api/history/7') return route.fulfill({ json: saved });
    if (path === '/api/history/42') return route.fulfill({ json: started });
    if (path === '/api/check' || path === '/api/check/batch') return start(route);
    return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
  });
  return sockets;
}

async function enterText(page) {
  await page.getByRole('tab', { name: 'Paste text' }).click();
  await page.getByRole('textbox', { name: 'Pasted text' }).fill(text);
  return page.getByRole('button', { name: 'Check references' });
}

const acceptStart = route => route.fulfill({ json: { session_id: session, check_id: started.id } });
const startAlert = page => page.getByRole('alert').filter({ hasText: 'Could not start the check' });

for (const [label, rejectStart, explanation] of [
  ['HTTP 500', route => route.fulfill({ status: 500, json: { detail: 'Synthetic server error' } }), /server/i],
  ['network abort', route => route.abort('connectionreset'), /connection/i],
  ['HTTP 405', route => route.fulfill({ status: 405, json: { detail: 'Synthetic write protection' } }), /not allowed/i],
  ['a 2xx without a session', route => route.fulfill({ json: { check_id: started.id } }), /could not be confirmed/i],
]) {
  test(`preserves the input and allows retry after ${label}`, async ({ page }) => {
    let attempts = 0;
    const sockets = await mockApi(page, route => ++attempts === 1 ? rejectStart(route) : acceptStart(route));
    await page.goto('/');
    const submit = await enterText(page);
    await submit.click();

    await expect(startAlert(page)).toContainText(explanation);
    await expect(page.getByRole('textbox', { name: 'Pasted text' })).toHaveValue(text);
    await expect(submit).toBeEnabled();
    expect(sockets).toHaveLength(0);

    await submit.click();
    await expect(page.getByRole('heading', { name: 'Pasted text' })).toBeVisible();
    await expect.poll(() => sockets.length).toBe(1);
    expect(attempts).toBe(2);
    await expect(startAlert(page)).toHaveCount(0);
  });
}

test('a failed batch start leaves the bulk URL input ready to retry', async ({ page }) => {
  await mockApi(page, route => route.fulfill({ status: 500 }));
  await page.goto('/');
  await page.getByRole('tab', { name: 'Bulk', exact: true }).click();
  await page.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }).click();
  const urls = page.getByPlaceholder(/Enter one URL or ArXiv ID per line/i);
  await urls.fill('https://example.invalid/synthetic-paper');
  const submit = page.getByRole('button', { name: 'Check 1 Paper' });
  await submit.click();
  await expect(startAlert(page)).toBeVisible();
  await expect(urls).toHaveValue('https://example.invalid/synthetic-paper');
  await expect(submit).toBeEnabled();
});

test('invalid bulk lines are named inline and never sent', async ({ page }) => {
  let starts = 0;
  await mockApi(page, route => { starts += 1; return route.fulfill({ status: 500 }); });
  await page.goto('/');
  await page.getByRole('tab', { name: 'Bulk', exact: true }).click();
  await page.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }).click();
  await page.getByPlaceholder(/Enter one URL or ArXiv ID per line/i).fill('not a url\nhttp://');
  const hints = page.getByRole('list', { name: 'Lines that cannot be checked' });
  await expect(hints).toContainText('Line 1: “not a url”');
  await expect(hints).toContainText('Line 2: “http://” – The URL has no valid host name');
  await expect(page.getByRole('button', { name: 'Check 0 papers' })).toBeDisabled();
  expect(starts).toBe(0);
});

for (const outcome of ['rejects', 'succeeds']) {
  test(`does not replace a newer selection when a pending start ${outcome}`, async ({ page }) => {
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    const sockets = await mockApi(page, async route => {
      await pending;
      if (outcome === 'rejects') return route.fulfill({ status: 500 });
      return acceptStart(route);
    });
    await page.goto('/');
    const submit = await enterText(page);
    await submit.click();
    await expect(page.getByRole('button', { name: 'Starting…' })).toBeDisabled();
    await openRecentCheck(page, saved.paper_title);
    const rejected = outcome === 'rejects' ? page.waitForEvent('console', message =>
      message.type() === 'error' && message.text().includes('[InputSection] Could not start the check')) : null;
    finish();
    if (rejected) await rejected;
    else await expect.poll(() => sockets.length).toBe(1);
    await expect(page.getByRole('heading', { name: saved.paper_title })).toBeVisible();
    await showRecentChecks(page);
    await expect(startAlert(page)).toHaveCount(0);
  });
}

test('a late success does not replace the input behind Settings', async ({ page }) => {
  let finish;
  const pending = new Promise(resolve => { finish = resolve; });
  const sockets = await mockApi(page, async route => { await pending; return acceptStart(route); });
  await page.goto('/');
  await (await enterText(page)).click();
  await expect(page.getByRole('button', { name: 'Starting…' })).toBeDisabled();
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const close = page.getByRole('button', { name: 'Close settings' });
  await expect(close).toBeVisible();
  finish();
  await expect.poll(() => sockets.length).toBe(1);
  await close.click();
  await expect(page.getByRole('textbox', { name: 'Pasted text' })).toHaveValue(text);
  await openRecentCheck(page, 'Pasted text');
  await expect(page.getByRole('heading', { name: 'Pasted text' })).toBeVisible();
});

test('a global file drop does not replace a pending input or queue another POST', async ({ page }) => {
  let finish;
  let attempts = 0;
  const pending = new Promise(resolve => { finish = resolve; });
  await mockApi(page, async route => {
    attempts += 1;
    await pending;
    return route.fulfill({ status: 500 });
  });
  await page.goto('/');
  const submit = await enterText(page);
  await submit.click();
  await expect(page.getByRole('button', { name: 'Starting…' })).toBeDisabled();
  await page.evaluate(() => {
    const dataTransfer = new DataTransfer();
    dataTransfer.items.add(new File(['Synthetic file'], 'synthetic.txt', { type: 'text/plain' }));
    document.dispatchEvent(new DragEvent('drop', { dataTransfer, bubbles: true, cancelable: true }));
  });
  finish();
  await expect(startAlert(page)).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Pasted text' })).toHaveValue(text);
  await expect(submit).toBeEnabled();
  expect(attempts).toBe(1);
});

test('an error after a valid start remains a scan error in the selected detail', async ({ page }) => {
  const sockets = await mockApi(page, acceptStart);
  await page.goto('/');
  await (await enterText(page)).click();
  await expect.poll(() => sockets.length).toBe(1);
  sockets[0].send(JSON.stringify({ type: 'error', session_id: session, check_id: started.id, message: 'Synthetic scan error' }));
  await expect(page.getByText('The check stopped with an error before any references were extracted.')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Pasted text' })).toBeVisible();
  await expect(startAlert(page)).toHaveCount(0);
});

test('a failed second start does not stop or mark the existing scan as failed', async ({ page }) => {
  let attempts = 0;
  const sockets = await mockApi(page, route => ++attempts === 1 ? acceptStart(route) : route.abort('connectionreset'));
  await page.goto('/');
  await (await enterText(page)).click();
  await expect(page.getByRole('heading', { name: 'Pasted text' })).toBeVisible();
  await expect.poll(() => sockets.length).toBe(1);

  await showRecentChecks(page);
  await (await enterText(page)).click();
  await expect(startAlert(page)).toBeVisible();
  await openRecentCheck(page, 'Pasted text');
  sockets[0].send(JSON.stringify({ type: 'references_extracted', session_id: session, check_id: started.id,
    total_refs: 1, references: [{ ref_uid: 'synthetic', index: 1, title: 'Synthetic live reference', status: 'pending' }] }));
  const paper = page.getByRole('region', { name: 'Document' });
  await expect(paper.getByRole('button', { name: '[1] Synthetic live reference.', exact: true })).toBeVisible();
  await expect(startAlert(page)).toHaveCount(0);
  expect(sockets).toHaveLength(1);
});
