import { test, expect } from '@playwright/test';
import { detailCheck, detailReferences } from '../src/spikes/detail-fixture.mjs';
import { openRecentCheck, showRecentChecks } from './helpers.js';

const results = detailReferences().slice(0, 2);
const [first, second] = results;
const check = { ...detailCheck(results), total_refs: results.length, processed_refs: results.length };
const editFailure = 'Fixture verification failed in the worker.';

async function openFixture(page, width) {
  const saves = [];
  const operations = new Map();
  const sockets = new Map();
  let savedCheck = check;
  await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
  await page.routeWebSocket('**/api/ws/**', socket => {
    sockets.set(new URL(socket.url()).pathname.split('/').at(-1), socket);
  });
  await page.route('**/api/**', route => {
    const request = route.request();
    const path = decodeURIComponent(new URL(request.url()).pathname);
    switch (path) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/llm-configs': return route.fulfill({ json: [] });
      case '/api/history': return route.fulfill({ json: [savedCheck] });
      case '/api/history/40': return route.fulfill({ json: savedCheck });
      case '/api/history/40/reextract-errors': return route.fulfill({ json: { operations: [] } });
      case '/api/reference-searches/active': return route.fulfill({ json: { operations: [] } });
      case '/api/history/40/references/uid:r1/verify-async':
      case '/api/history/40/references/uid:r2/verify-async': {
        const referenceKey = path.split('/').at(-2);
        saves.push({ referenceKey, method: request.method(), body: request.postDataJSON() });
        const operation = {
          check_id: check.id, reference_key: referenceKey, operation_type: 'verify', status: 'queued',
          operation_id: 'fixture-edit-' + saves.length, session_id: 'fixture-verify-' + saves.length, created: true,
        };
        operations.set(operation.operation_id, operation);
        return route.fulfill({ status: 202, json: operation });
      }
      default: {
        const operation = operations.get(path.split('/').at(-1));
        if (path.startsWith('/api/reference-searches/') && operation) return route.fulfill({ json: operation });
        return route.fulfill({ status: 404, json: { detail: 'Not in fixture: ' + path } });
      }
    }
  });
  await page.goto('/');
  if (width === 390) await page.getByRole('button', { name: 'Open menu' }).click();
  await showRecentChecks(page);
  await openRecentCheck(page, check.paper_title);
  async function finishSave(number, { title, error } = {}) {
    const operation = operations.get('fixture-edit-' + number);
    await expect.poll(() => sockets.has(operation.session_id)).toBe(true);
    const original = savedCheck.results.find(row => 'uid:' + row.ref_uid === operation.reference_key);
    const reference = error ? undefined : { ...original, title, cited_metadata: { ...original.cited_metadata, title } };
    if (reference) savedCheck = { ...savedCheck, results: savedCheck.results.map(row => row.ref_uid === reference.ref_uid ? reference : row) };
    const snapshot = {
      ...operation, sequence: 2, reference, status: error ? 'error' : 'completed', error_message: error,
    };
    operations.set(operation.operation_id, snapshot);
    sockets.get(operation.session_id).send(JSON.stringify({
      ...snapshot, type: error ? 'reference_search_error' : 'reference_search_completed', message: error,
    }));
  }
  return { saves, finishSave };
}

const widthOf = async locator => (await locator.boundingBox()).width;
async function expectWidth(locator, target) {
  await expect(locator).toBeVisible();
  await expect.poll(() => widthOf(locator)).toBeCloseTo(target, 1);
}
const editButton = page => page.getByRole('button', { name: 'Edit original text' });
const editor = page => page.getByRole('form', { name: /^Edit reference/ });
const card = (page, row) => page.getByRole('article', { name: row.title });

async function widenCard(page, handle, delta) {
  const box = await handle.boundingBox();
  const x = box.x + box.width / 2;
  const y = Math.max(box.y, 100) + 60;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await expect(handle).toHaveAttribute('data-dragging', 'true');
  await page.mouse.move(x - delta, y + 75, { steps: 4 });
  await page.mouse.up();
  await expect(handle).not.toHaveAttribute('data-dragging', 'true');
}

test('desktop edits occupy the same card track while pointer and keyboard resize it', async ({ page }) => {
  const { saves, finishSave } = await openFixture(page, 1440);
  const slot = page.locator('.sv-canvas__aside');
  const paper = page.getByRole('region', { name: 'Document' });
  const handle = page.getByRole('separator', { name: 'Resize document and change card' });
  await expect(slot.getByRole('article')).toBeVisible();
  await widenCard(page, handle, 24);
  const cardWidth = await widthOf(slot);
  const paperWidth = await widthOf(paper);

  await editButton(page).click();
  const form = editor(page);
  const titleField = form.getByRole('textbox', { name: 'Title' });
  await expect(slot.getByRole('form')).toBeVisible();
  await expect(card(page, first)).toHaveCount(0);
  await expect(titleField).toBeFocused();
  await expectWidth(form, cardWidth);
  await titleField.fill('Edited desktop title');
  await widenCard(page, handle, 48);
  await expectWidth(form, cardWidth + 48);
  await expectWidth(paper, paperWidth - 48);
  await handle.press('ArrowRight');
  const editedWidth = cardWidth + 40;
  await expectWidth(form, editedWidth);
  await expect(titleField).toHaveValue('Edited desktop title');

  await form.getByRole('button', { name: 'Cancel' }).click();
  await expectWidth(card(page, first), editedWidth);
  await expect(editButton(page)).toBeFocused();
  expect(saves).toHaveLength(0);

  await editButton(page).click();
  await expect(titleField).toHaveValue(first.title);
  await titleField.fill('Saved desktop title');
  const save = form.getByRole('button', { name: 'Save and check' });
  await save.click();
  await expect.poll(() => saves.length).toBe(1);
  await expect(form).toHaveAttribute('aria-busy', 'true');
  await page.setViewportSize({ width: 1090, height: 1000 });
  await expect(page.locator('.sv-entry.is-selected').getByRole('form')).toBeVisible();
  await expect(form).toHaveAttribute('aria-busy', 'true');
  await expect(titleField).toHaveValue('Saved desktop title');
  await finishSave(1, { error: editFailure });
  await expect(form.getByRole('alert')).toHaveText(editFailure);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await expect(slot.getByRole('form')).toBeVisible();
  await expect(form.getByRole('alert')).toHaveText(editFailure);
  await expect(titleField).toHaveValue('Saved desktop title');
  await save.click();
  await expect.poll(() => saves.length).toBe(2);
  await expect(form).toHaveAttribute('aria-busy', 'true');
  await finishSave(2, { title: 'Saved desktop title' });
  await expect(form).toHaveCount(0);
  await expectWidth(card(page, { title: 'Saved desktop title' }), editedWidth);
  await expect(editButton(page)).toBeFocused();
  expect(saves).toHaveLength(2);
  expect(saves[1]).toMatchObject({ referenceKey: 'uid:r1', method: 'POST', body: {
    manual_edit: true, force_all_databases: true, overrides: { title: 'Saved desktop title' },
  } });
});

test('at 390px the editor stays below the selected entry and switches without draft bleed', async ({ page }) => {
  const { saves, finishSave } = await openFixture(page, 390);
  const paper = page.getByRole('region', { name: 'Document' });
  const selected = paper.locator('.sv-entry.is-selected');
  const form = editor(page);
  const titleField = form.getByRole('textbox', { name: 'Title' });
  await expect(selected.getByRole('article')).toBeVisible();
  const inlineWidth = await widthOf(card(page, first));

  await editButton(page).click();
  await expect(selected.getByRole('form', { name: 'Edit reference [1]' })).toBeVisible();
  await expectWidth(form, inlineWidth);
  await expect(page.getByRole('separator', { name: /^Resize/ })).toHaveCount(0);
  const entryBox = await selected.getByRole('button', { name: /^\[1\] / }).boundingBox();
  const formBox = await form.boundingBox();
  expect(formBox.y).toBeGreaterThanOrEqual(entryBox.y + entryBox.height);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await expect(titleField).toBeFocused();
  await titleField.fill('Discard on selection change');

  await paper.getByRole('button', { name: /^\[2\] / }).click();
  await expect(form).toHaveCount(0);
  await expect(selected.getByRole('article', { name: second.title })).toBeVisible();
  await editButton(page).click();
  await expect(selected.getByRole('form', { name: 'Edit reference [2]' })).toBeVisible();
  await expect(titleField).toHaveValue(second.title);
  await form.getByRole('button', { name: 'Close reference editor' }).click();
  await expect(card(page, second)).toBeVisible();
  await expect(editButton(page)).toBeFocused();
  expect(saves).toHaveLength(0);

  await editButton(page).click();
  await titleField.fill('Saved mobile title');
  await form.getByRole('button', { name: 'Save and check' }).click();
  await expect.poll(() => saves.length).toBe(1);
  await expect(form).toHaveAttribute('aria-busy', 'true');
  await finishSave(1, { title: 'Saved mobile title' });
  await expect(form).toHaveCount(0);
  await expectWidth(card(page, { title: 'Saved mobile title' }), inlineWidth);
  expect(saves).toHaveLength(1);
  expect(saves[0]).toMatchObject({ referenceKey: 'uid:r2', method: 'POST', body: {
    manual_edit: true, overrides: { title: 'Saved mobile title' },
  } });
});
