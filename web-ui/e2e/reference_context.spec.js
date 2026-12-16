import { mkdir } from 'node:fs/promises';
import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const title = 'Synthetic study of shoreline measurement';
const shared = 'The baseline and the high-resolution method agree [1], [36].';
const later = [
  { sentence: 'A later comparison [37] finds no drift.', marker: '[37]', before: 'Drift was a concern in early surveys.', after: 'The trend therefore holds.' },
  ...[2, 3, 4, 5, 6].map(n => ({ sentence: 'Survey ' + n + ' repeats the comparison [37].', marker: '[37]', before: '', after: '' })),
];
const refs = [
  { title: 'Baseline method', label: 1, sentence: shared, marker: '[1]' },
  { title: 'Independent check', sentence: 'An independent check confirms the measured trend.' },
  { title: 'Supplementary record without context' },
  { title: 'Calibration study', label: 2, sentence: 'The calibration study [2] covers tidal effects.', marker: '[2]' },
  { title: 'Sampling design', label: 7, sentence: 'We reuse the sampling design [7].', marker: '[7]' },
  { title: 'Seasonal adjustment', label: 8, sentence: 'We adjust for seasonality [8].', marker: '[8]' },
  { title: 'High-resolution method', label: 36, sentence: shared, marker: '[36]' },
  { title: 'Longitudinal comparison', label: 37, contexts: later },
  { title: 'Archive record without context', label: 36 },
].map(({ title, label, sentence, marker, contexts }, index) => ({
  title, index, ref_uid: 'synthetic-' + index, entry_number: label,
  authors: ['Ada Example'], year: 2024, venue: 'Journal of Coastal Measurement', status: index === 0 ? 'error' : label === 8 ? 'verified' : 'warning',
  warnings: label === 8 ? [] : [{ warning_type: 'year', warning_details: 'The publication year needs review.' }],
  errors: index === 0 ? [{ error_type: 'year', error_details: 'The publication year is incorrect.' }] : [],
  ...(sentence && { citation_contexts: [{ sentence, marker }] }),
  ...(contexts && { citation_contexts: contexts }),
}));

async function expectUnclippedButtonLabel(button, text) {
  const geometry = await button.locator('.sv-dbtn__label').evaluate(label => {
    const range = document.createRange();
    range.selectNodeContents(label);
    const textRect = range.getBoundingClientRect();
    const owner = label.closest('button');
    const buttonRect = owner.getBoundingClientRect();
    const iconRect = owner.querySelector('.sv-dbtn__icon').getBoundingClientRect();
    const dialogRect = owner.closest('[role="dialog"]').getBoundingClientRect();
    return {
      scrollWidth: label.scrollWidth,
      clientWidth: label.clientWidth,
      inside: textRect.left >= Math.max(0, buttonRect.left, dialogRect.left) &&
        textRect.right <= Math.min(document.documentElement.clientWidth, buttonRect.right, dialogRect.right),
      overlapsIcon: textRect.left < iconRect.right && textRect.right > iconRect.left,
    };
  });
  expect.soft(geometry.scrollWidth, text + ' must fit without ellipsis').toBeLessThanOrEqual(geometry.clientWidth);
  expect.soft(geometry.inside, text + ' must fit inside the visible dialog').toBe(true);
  expect.soft(geometry.overlapsIcon, text + ' must not overlap the trash icon').toBe(false);
}

for (const width of [1440, 390]) {
  test('reference provenance and context switching at ' + width + 'px', async ({ page }) => {
    const height = width === 390 ? 844 : 1000;
    await page.setViewportSize({ width, height });
    let results = refs;
    let removed = [];
    let releaseRemoval;
    const pendingRemoval = new Promise(resolve => { releaseRemoval = resolve; });
    const check = () => ({ id: 481, paper_title: title, paper_source: 'synthetic.docx', source_type: 'file',
      timestamp: new Date().toISOString(), status: 'completed', total_refs: refs.length, results, removed_references: removed });
    await page.route('**/api/**', async route => {
      switch (decodeURIComponent(new URL(route.request().url()).pathname)) {
        case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
        case '/api/history': return route.fulfill({ json: [check()] });
        case '/api/history/481': return route.fulfill({ json: check() });
        case '/api/history/481/references/uid:synthetic-1':
          expect(route.request().method()).toBe('DELETE');
          await pendingRemoval;
          removed = [{ position: 1, reference: refs[1] }];
          results = results.filter(ref => ref.ref_uid !== 'synthetic-1');
          return route.fulfill({ json: { removed: true, removed_reference: removed[0] } });
        case '/api/references/seen/remove': return route.fulfill({ json: { removed: false } });
        case '/api/history/481/reextract-errors': return route.fulfill({ json: { operations: [] } });
        case '/api/llm-configs': return route.fulfill({ json: [] });
        case '/api/databases/health': return route.fulfill({ json: {
          checked_at: new Date().toISOString(), providers: [{ provider: 'crossref', label: 'Crossref', status: 'ok', enabled: true }],
        } });
        default: return route.fulfill({ status: 404, json: { detail: 'Not in fixture: ' + new URL(route.request().url()).pathname } });
      }
    });
    await page.goto('/');
    if (width === 390) await page.getByRole('button', { name: 'Open menu' }).click();
    await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
    await page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: title, exact: true }).click();
    const paper = page.getByRole('region', { name: 'Document' });
    const excerpt = paper.locator('.sv-paper__body');
    const side = page.getByRole('complementary', { name: 'References overview' });
    const grid = side.getByRole('list', { name: 'References by status' });
    const baseline = grid.getByRole('button', { name: /^Reference 1: Baseline/ });
    const high = grid.getByRole('button', { name: /^Reference 36: High-resolution/ });
    const later = grid.getByRole('button', { name: /^Reference 37: Longitudinal/ });
    const archival = grid.getByRole('button', { name: /^Reference 36: Archive/ });

    // Without a selection the excerpt shows the first reference of the view.
    await expect(excerpt.getByRole('button', { name: 'Open reference 1' })).toBeVisible();
    await expect(excerpt.getByRole('listitem')).toHaveCount(1);
    await side.getByRole('button', { name: /^Warning/ }).click();
    await expect(baseline).toBeDisabled();
    await expect(excerpt).toContainText('An independent check confirms the measured trend.');
    await expect(excerpt.getByRole('button', { name: 'Open reference 1' })).toHaveCount(0);
    await side.getByRole('button', { name: 'Show all' }).click();

    await baseline.click();
    await expect(excerpt.getByRole('button', { name: 'Open reference 1' })).toBeInViewport();
    await high.click();
    await expect(excerpt.getByRole('button', { name: 'Open reference 36' })).toBeInViewport();
    await expect(excerpt.getByText('The baseline and the high-resolution method agree', { exact: false })).toHaveCount(1);
    await high.focus();
    await high.press('Enter');
    await expect(high).toBeFocused();
    await expect(high).toHaveAttribute('aria-pressed', 'true');
    await expect(archival).toHaveAttribute('aria-pressed', 'false');
    await expect(page.getByRole('article', { name: /^High-resolution method/ })).toBeVisible();

    // Six occurrences: four first, the rest on demand, back to four after a switch.
    await later.click();
    await expect(excerpt.getByRole('button', { name: 'Open reference 37' }).first()).toBeInViewport();
    await expect(excerpt.getByRole('button', { name: 'Open reference 36' })).toHaveCount(0);
    await expect(excerpt.getByRole('listitem')).toHaveCount(4);
    await expect(excerpt.getByRole('listitem').first()).toHaveText('Drift was a concern in early surveys. A later comparison [37] finds no drift. The trend therefore holds.');
    await excerpt.getByRole('button', { name: 'Show more (2)' }).click();
    await expect(excerpt.getByRole('listitem')).toHaveCount(6);
    await high.click();
    await expect(excerpt.getByRole('listitem')).toHaveCount(1);
    await later.click();
    await expect(excerpt.getByRole('listitem')).toHaveCount(4);
    const { violations } = await new AxeBuilder({ page }).include('.sv-detail')
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
    expect(violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([]);
    if (process.env.SHOT_DIR) {
      await mkdir(process.env.SHOT_DIR, { recursive: true });
      await page.screenshot({ path: process.env.SHOT_DIR + '/bugcheck-' + width + '-context.png' });
    }

    await archival.click();
    await expect(archival).toHaveAttribute('aria-pressed', 'true');
    await expect(high).toHaveAttribute('aria-pressed', 'false');
    const card = page.getByRole('article', { name: /^Archive record without context/ });
    await expect(paper.getByRole('button', { name: /^\[36\].*Archive record/ })).toBeInViewport();
    await expect(card.getByText('none', { exact: true }).first()).toBeVisible();
    // A selected reference without in-text citations shows no excerpt, not another reference's.
    await expect(excerpt).toHaveCount(0);
    await card.getByRole('button', { name: 'Close reference card' }).click();
    await expect(archival).toHaveAttribute('aria-pressed', 'false');

    const unnumbered = grid.getByRole('button', { name: /^Reference 2 \(list position\): Independent check/ });
    await expect(unnumbered).toHaveText('[2]');
    await expect(unnumbered).toHaveAttribute('title', 'List position, not a citation number');
    await expect(paper.getByRole('button', { name: /^\[2\] .*Independent check/ })).toBeVisible();
    await expect(excerpt.getByRole('button', { name: 'Open reference 1' })).toBeVisible();
    await expect(excerpt).not.toContainText('An independent check');
    await unnumbered.click();
    await expect(excerpt.getByRole('button', { name: 'Open position 2' })).toHaveCount(0);
    await expect(excerpt.getByText('An independent check confirms the measured trend.')).toBeInViewport();
    await side.getByRole('button', { name: /^Warning/ }).click();
    await expect(paper.getByText('Showing 7 of 9 references')).toBeVisible();
    await paper.getByRole('button', { name: 'Remove reference' }).click();
    const removeDialog = page.getByRole('dialog', { name: 'Remove reference [2]?' });
    const remove = removeDialog.getByRole('button', { name: 'Remove', exact: true });
    await page.evaluate(() => document.fonts.ready);
    await expectUnclippedButtonLabel(remove, 'Remove');
    try {
      await remove.click();
      const removing = removeDialog.getByRole('button', { name: 'Removing…', exact: true });
      await expect(removing).toBeDisabled();
      await expectUnclippedButtonLabel(removing, 'Removing…');
    } finally {
      releaseRemoval();
    }
    await expect(side.getByRole('heading', { name: '8 references · 1 removed' })).toBeVisible();
    await expect(grid.getByRole('img', { name: 'Reference 2 (list position): Independent check — removed' })).toHaveText('[2]');
    await expect(grid.getByRole('button', { name: /^Reference 2 \(list position\): Supplementary record/ })).toHaveText('[2]');
    // The removed reference never becomes the default; the first warning entry has no
    // citations, so the first one with citations is shown.
    await expect(excerpt).toContainText('The calibration study [2] covers tidal effects.');
    await expect(excerpt).not.toContainText('An independent check');
    await expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  });
}
