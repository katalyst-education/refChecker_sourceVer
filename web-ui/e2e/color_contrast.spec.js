import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { focusRingContrast, openRecentCheck, openSettings } from './helpers.js';

const reference = {
  index: 0, entry_number: 1, ref_uid: 'contrast-reference', title: 'Fixture reference',
  authors: ['Ada Example'], year: 2024, venue: 'Journal of Examples', status: 'error',
  errors: [{ error_type: 'year', error_details: 'The publication year is incorrect.' }],
  corrected_reference: { year: 2025 },
  citation_contexts: [{ sentence: 'The baseline [1] is reproduced.', marker: '[1]' }],
};
const check = {
  id: 401, paper_title: 'Synthetic contrast check', timestamp: '2026-01-01T10:00:00Z',
  status: 'completed', total_refs: 1, results: [reference],
  citation_order: { has_text: true, abstained: true, abstain_reason: 'body too short', issues: [],
    badge: { label: 'n/a', color: '#6b7280' } },
};
const batch = {
  batch_id: 'contrast-batch', batch_label: 'Synthetic contrast batch', total: 2,
  checks: [
    { ...check, id: 402, batch_id: 'contrast-batch', errors_count: 1, warnings_count: 1, unverified_count: 1, total_refs: 4 },
    { ...check, id: 403, batch_id: 'contrast-batch', status: 'error', total_refs: 0, results: [] },
  ],
};
const responses = {
  '/api/auth/providers': { providers: [], multiuser: false },
  '/api/history': [check],
  '/api/history/401': check,
  '/api/history/401/reextract-errors': { operations: [] },
  '/api/folders': [],
  '/api/check/401/attachments': { limits: { files: 100, file_bytes: 26214400, total_bytes: 524288000 }, files: [
    ['assigned', 'Title and author match.', reference.ref_uid], ['uncertain', 'The title matches, but the year does not.', null],
    ['none', 'No reference with this title or identifier was found.', null], ['reading', 'The file is being read.', null],
  ].map(([state, reason, own], index) => ({
    id: index + 1, name: 'fixture-' + state + '.pdf', type: 'PDF', size: 2048, archive: null, reference: own,
    match: { state, reason, candidates: ['assigned', 'uncertain'].includes(state) ? [reference.ref_uid] : [] },
  })) },
  '/api/check/401/retractions': { clean: 0, no_doi: 0, unknown: 0, pending: 0, results: [
    { index: 1, status: 'retracted', title: 'Fixture reference', doi: '10.5555/retracted' }] },
  '/api/llm-configs': [],
  '/api/references/seen/checks': { checks: [{ id: check.id, title: check.paper_title, timestamp: '2026-01-01 12:00:00' }] },
  '/api/references/seen': { total: 1, check: { removed: 0, kept: 1 }, items: [{
    ...reference, identity_key: reference.ref_uid, times_seen: 1, stays: true,
    last_seen_check_id: check.id, last_seen_paper_title: check.paper_title,
  }] },
  '/api/settings': { extraction_mode: { value: 'cascade' }, db_path: { value: '' } },
  '/api/settings/semantic-scholar': { has_key: false },
  '/api/settings/google-books': { has_key: false },
  '/api/settings/springer-nature': { has_key: false },
  '/api/settings/paperclip': { has_key: false },
  '/api/settings/contact-email': { contact_email: '' },
  '/api/authenticated-sources/session': { active: false },
  '/api/user/preferences': {},
  '/api/reference-searches/active': { operations: [] },
  '/api/version': { version: 'test' },
  '/api/batch/contrast-batch': batch,
  '/api/databases/download/status': { tasks: {} },
};

async function checkContrast(page, surface) {
  const { violations } = await new AxeBuilder({ page }).withRules(['color-contrast']).analyze();
  const failures = violations.flatMap(({ id, impact, nodes }) => nodes.map(({ target, failureSummary }) =>
    `${id} (${impact}) ${target.join(' → ')}: ${failureSummary}`));
  expect.soft(failures, `${surface}: WCAG AA text contrast`).toEqual([]);
}

for (const colorScheme of ['light', 'dark']) {
  test(`text contrast on core surfaces (${colorScheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname;
      const method = route.request().method();
      if (method === 'POST' && path === '/api/databases/health') {
        return route.fulfill({ json: { providers: [{ provider: 'crossref', label: 'Crossref', status: 'ok', enabled: true }] } });
      }
      if (method === 'GET' && Object.hasOwn(responses, path)) {
        return route.fulfill({ json: responses[path] });
      }
      return route.fulfill({ status: 404 });
    });
    await page.goto('/');
    await expect(page.getByRole('region', { name: 'Recent checks' })
      .getByRole('button', { name: check.paper_title, exact: true })).toBeVisible();
    const root = page.locator('html');
    if (colorScheme === 'dark') await expect(root).toHaveClass(/\bdark\b/);
    else await expect(root).not.toHaveClass(/\bdark\b/);
    await checkContrast(page, 'Start and recent checks');
    const files = page.getByRole('dialog', { name: 'Reference files' });
    await page.getByRole('button', { name: 'Attach files' }).click();
    await files.getByLabel('Choose reference files').setInputFiles([
      { name: 'fixture.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-') }, { name: 'fixture.txt', mimeType: 'text/plain', buffer: Buffer.from('x') }]);
    await expect(files.getByRole('alert')).toBeVisible();
    await checkContrast(page, 'Reference files of a new check');
    await files.getByRole('button', { name: 'Done' }).click();

    await openRecentCheck(page, check.paper_title);
    await expect(page.getByRole('article', { name: reference.title })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Reference files of [1]' })).toBeVisible();
    await checkContrast(page, 'Check detail');
    await page.getByRole('button', { name: 'Reference files (4)' }).click();
    await expect(files.getByText('Match uncertain:')).toBeVisible();
    await checkContrast(page, 'Reference files of a check');
    await files.getByRole('button', { name: 'Done' }).click();
    await page.getByRole('button', { name: 'More views' }).click();
    await page.getByRole('menuitem', { name: 'Check details' }).click();
    await expect(page.getByRole('region', { name: 'Reference counts' })).toBeVisible();
    await checkContrast(page, 'Check details');
    await page.getByRole('button', { name: 'Back to the document view' }).click();
    await page.getByRole('button', { name: 'More views' }).click();
    await page.getByRole('menuitem', { name: 'Classic reference list' }).click();
    await expect(page.getByRole('region', { name: 'Classic reference list' })
      .getByRole('button', { name: 'Remove', exact: true })).toBeVisible();
    await checkContrast(page, 'Classic reference list');
    await page.getByRole('button', { name: 'Back to the document view' }).click();
    await page.getByRole('button', { name: 'More views' }).click();
    await page.getByRole('menuitem', { name: 'Corrections overview' }).click();
    await expect(page.getByText(reference.errors[0].error_details, { exact: false }).first()).toBeVisible();
    await checkContrast(page, 'Corrections');
    await page.getByRole('button', { name: 'Edit', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Save edit', exact: true })).toBeVisible();
    await page.getByRole('button', { name: '+ Add reference', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Save reference', exact: true })).toBeVisible();
    await checkContrast(page, 'Corrections: edit and add forms');
    await page.getByRole('button', { name: 'Customize style', exact: true }).click();
    const hideStyle = page.getByRole('button', { name: 'Hide style options', exact: true });
    await hideStyle.hover();
    await checkContrast(page, 'Corrections: open style options on hover');

    await page.getByRole('navigation', { name: 'SourceVerifier sections' })
      .getByRole('button', { name: 'Reference library' }).click();
    await expect(page.getByRole('table', { name: 'References' }).getByText(reference.title, { exact: true })).toBeVisible();
    await checkContrast(page, 'Reference library');
    await page.getByRole('combobox', { name: 'Show the references of one check' }).selectOption(String(check.id));
    await expect(page.getByRole('region', { name: 'References of this check' })).toBeVisible();
    await page.getByRole('button', { name: 'Manage library' }).click();
    await expect(page.getByRole('menuitem', { name: 'Clear library' })).toBeVisible();
    await checkContrast(page, 'Reference library: one check and the menu');
    await page.getByRole('menuitem', { name: 'Clear library' }).press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Clear library' });
    for (const name of ['Cancel', 'Clear library']) {
      const button = dialog.getByRole('button', { name });
      await expect(button).toBeFocused();
      expect.soft(await focusRingContrast(button), `focus ring on “${name}”`).toBeGreaterThanOrEqual(3);
      await page.keyboard.press('Tab');
    }
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();

    await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'My folders' }).click();
    await page.getByRole('button', { name: /new folder/i }).first().click();
    const folder = page.getByRole('dialog');
    await folder.getByRole('textbox', { name: 'Folder name' }).fill('Synthetic folder');
    const create = folder.locator('.sv-button--primary');
    await folder.getByRole('button', { name: 'Cancel' }).press('Tab');
    await expect(create).toBeFocused();
    expect.soft(await focusRingContrast(create), 'focus ring on the primary button').toBeGreaterThanOrEqual(3);
    await page.keyboard.press('Escape');

    await openSettings(page);
    const settings = page.getByRole('main', { name: 'Settings' });
    for (const section of ['General', 'Language models', 'API keys']) {
      await settings.getByRole('button', { name: section, exact: true }).click();
      await expect(settings.getByRole('region', { name: section, exact: true })).toBeVisible();
      await checkContrast(page, `Settings: ${section}`);
    }

    await page.goto('/batch/' + batch.batch_id);
    await expect(page.getByRole('button', { name: 'Delete all', exact: true })).toBeVisible();
    await checkContrast(page, 'Batch summary');
    await page.getByTitle('Click to filter to papers with verification errors').click();
    await checkContrast(page, 'Batch summary: error filter');
  });
}
