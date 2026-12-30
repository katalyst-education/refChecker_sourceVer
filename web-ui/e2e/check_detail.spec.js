import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { verifyDetail } from '../src/spikes/verify-detail.mjs';
import { detailCheck, detailReferences } from '../src/spikes/detail-fixture.mjs';

test('check detail: document, states, filter, lists, removal, sharing, chat and 390px', async ({ page }) => {
  test.setTimeout(120_000);
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [{ id: 1, name: 'Local vLLM', provider: 'vllm', model: 'ds41', is_default: true, has_key: true }] });
    return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
  });
  await page.goto('/');
  await verifyDetail(page, {
    expect,
    shot: () => {},
    checkA11y: async (target, label, selector) => {
      const { violations } = await new AxeBuilder({ page: target }).include(selector)
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
      expect(violations.filter(({ impact }) => impact === 'serious' || impact === 'critical'), label).toEqual([]);
    },
  });
});

test('Keep original asks for a verdict, persists it across reload and supports undo', async ({ page }) => {
  const checkerReference = detailReferences().find(ref => ref.ref_uid === 'r12');
  let reference = checkerReference;
  const decisions = [];
  const check = () => ({ ...detailCheck([reference]), processed_refs: 1, total_refs: 1 });
  await page.route('**/api/**', route => {
    const request = route.request();
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/history') return route.fulfill({ json: [check()] });
    if (path === '/api/history/40') return route.fulfill({ json: check() });
    if (path === '/api/history/40/reextract-errors') return route.fulfill({ json: { operations: [] } });
    if (path === '/api/history/40/references/uid:r12/warning-decision' && request.method() === 'POST') {
      const { decision } = request.postDataJSON();
      decisions.push(decision);
      if (decision === 'undo_kept') reference = checkerReference;
      else if (['kept_verified', 'kept_unverified'].includes(decision)) {
        const status = decision.slice('kept_'.length);
        reference = { ...checkerReference, status, errors: [], warnings: [], suggestions: [], corrected_reference: null,
          user_verdict: { status, original: { status: checkerReference.status, errors: checkerReference.errors } } };
      } else return route.fulfill({ status: 400 });
      return route.fulfill({ json: { decision, reference } });
    }
    return route.fulfill({ status: 404 });
  });

  await page.goto('/check/40');
  const main = page.getByRole('main', { name: 'SourceVerifier check workspace', exact: true });
  const card = main.getByRole('article', { name: checkerReference.title, exact: true });
  const keep = card.getByRole('button', { name: 'Keep original', exact: true });
  const prompt = card.getByRole('group', { name: 'Keep the reference as cited and mark it as', exact: true });
  const undo = card.getByRole('button', { name: 'Undo decision', exact: true });
  const recheck = count => main.getByRole('button', { name: 'Re-check open references (' + count + ')', exact: true });

  await expect(recheck(1)).toBeEnabled();
  await keep.click();
  await expect(prompt.getByRole('button', { name: 'Verified', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(prompt).toHaveCount(0);
  await expect(keep).toBeFocused();
  expect(decisions).toEqual([]);

  await keep.click();
  await prompt.getByRole('button', { name: 'Verified', exact: true }).click();
  await expect(card.getByText('Verified by you.', { exact: true })).toBeVisible();
  await expect(undo).toBeFocused();
  await expect(recheck(0)).toBeDisabled();

  await page.reload();
  await expect(card.getByText('Verified by you.', { exact: true })).toBeVisible();
  await card.getByText('Original checker findings', { exact: true }).click();
  await expect(card.getByText('Scientific Reports 13 · 2023', { exact: true })).toBeVisible();
  await undo.click();
  await expect(keep).toBeFocused();
  await expect(card.getByText('Year doesn’t match the published record.', { exact: true })).toBeVisible();

  await keep.click();
  await prompt.getByRole('button', { name: 'Unverified', exact: true }).click();
  await expect(card.getByText('Marked unverified by you.', { exact: true })).toBeVisible();
  await expect(recheck(1)).toBeEnabled();
  expect(decisions).toEqual(['kept_verified', 'undo_kept', 'kept_unverified']);
});

test('Corrections overview asks for the same Keep original verdict and supports undo', async ({ page }) => {
  const checkerReference = detailReferences().find(ref => ref.ref_uid === 'r12');
  // The checker's finding the server keeps for Undo (backend/user_verdict.py).
  const findingFields = ['status', 'errors', 'warnings', 'suggestions', 'corrected_reference'];
  let reference = checkerReference;
  const decisions = [];
  const check = () => ({ ...detailCheck([reference]), processed_refs: 1, total_refs: 1 });
  await page.route('**/api/**', route => {
    const request = route.request();
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/history') return route.fulfill({ json: [check()] });
    if (path === '/api/history/40') return route.fulfill({ json: check() });
    if (path === '/api/history/40/reextract-errors') return route.fulfill({ json: { operations: [] } });
    if (path === '/api/history/40/references/uid:r12/warning-decision' && request.method() === 'POST') {
      const { decision } = request.postDataJSON();
      decisions.push(decision);
      if (decision === 'undo_kept') reference = checkerReference;
      else if (['kept_verified', 'kept_unverified'].includes(decision)) {
        const status = decision.slice('kept_'.length);
        const original = Object.fromEntries(findingFields.filter(field => field in checkerReference).map(field => [field, checkerReference[field]]));
        reference = { ...checkerReference, status, errors: [], warnings: [], suggestions: [], corrected_reference: null,
          user_verdict: { status, original } };
      } else return route.fulfill({ status: 400 });
      return route.fulfill({ json: { decision, reference } });
    }
    return route.fulfill({ status: 404 });
  });

  await page.goto('/check/40');
  const main = page.getByRole('main', { name: 'SourceVerifier check workspace', exact: true });
  await main.getByRole('button', { name: 'More views', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Corrections overview', exact: true }).click();
  const overview = main.getByRole('region', { name: 'Corrections overview', exact: true });
  const keep = overview.getByRole('button', { name: 'Keep original', exact: true });
  const prompt = overview.getByRole('group', { name: 'Keep the reference as cited and mark it as', exact: true });
  const undo = overview.getByRole('button', { name: 'Undo decision', exact: true });

  await keep.click();
  await expect(prompt.getByRole('button', { name: 'Verified', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(prompt).toHaveCount(0);
  await expect(keep).toBeFocused();
  expect(decisions).toEqual([]);

  await keep.click();
  await prompt.getByRole('button', { name: 'Unverified', exact: true }).click();
  await expect(overview.getByText('Marked unverified by you', { exact: true })).toBeVisible();
  await expect(undo).toBeFocused();
  await expect(keep).toHaveCount(0);

  await undo.click();
  await expect(keep).toBeFocused();
  await expect(overview.getByText('Marked unverified by you', { exact: true })).toHaveCount(0);

  await keep.click();
  await prompt.getByRole('button', { name: 'Verified', exact: true }).click();
  await expect(overview.getByText('Verified by you', { exact: true })).toBeVisible();
  await expect(undo).toBeFocused();
  expect(decisions).toEqual(['kept_unverified', 'undo_kept', 'kept_verified']);
});
