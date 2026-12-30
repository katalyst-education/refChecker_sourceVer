import { mkdir } from 'node:fs/promises';
import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const title = 'Synthetic study of shoreline measurement';
const shared = 'The baseline and the high-resolution method agree [1], [36].';
const later = [
  { sentence: 'A later comparison [37] finds no drift.', marker: '[37]', before: 'Drift was a concern in early surveys.', after: 'The trend therefore holds.' },
  // Long enough that all six passages exceed the 230px card lead on desktop.
  ...[2, 3, 4, 5, 6].map(n => ({ sentence: 'Survey ' + n + ' repeats the comparison [37].', marker: '[37]',
    before: 'Survey ' + n + ' revisits every transect of the original campaign with the same instruments.', after: 'Its residuals stay within the stated tolerance.' })),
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
// Ensure reference [37] is well below the opening viewport even on desktop.
refs.splice(7, 0, ...Array.from({ length: 24 }, (_, i) => ({
  title: 'Additional coastal survey ' + (i + 1), status: 'verified',
  ref_uid: 'filler-' + i, index: 100 + i, entry_number: 50 + i,
})));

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

async function openSynthetic(page, width, { bib = false } = {}) {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
  await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' });
  const results = bib ? refs.map(ref => ({ ...ref, citation_contexts: [], citation_count: 0 })) : refs;
  const state = { results, removed: [] };
  const check = () => ({ id: 481, paper_title: title, paper_source: bib ? 'synthetic.bib' : 'synthetic.docx', source_type: 'file',
    ...(bib && { bibliography_source_kind: 'bib' }),
    // The saved history total still includes removed snapshots; mutation responses count active rows.
    timestamp: new Date().toISOString(), status: 'completed', total_refs: state.results.length + state.removed.length,
    results: state.results, removed_references: state.removed });
  await page.route('**/api/**', route => {
    const pathname = decodeURIComponent(new URL(route.request().url()).pathname);
    switch (pathname) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/history': return route.fulfill({ json: [check()] });
      case '/api/history/481': return route.fulfill({ json: check() });
      case '/api/history/481/references/uid:synthetic-0':
      case '/api/history/481/references/uid:synthetic-1': {
        expect(route.request().method()).toBe('DELETE');
        const uid = pathname.split(':').at(-1);
        const position = state.results.findIndex(ref => ref.ref_uid === uid);
        const removed = { position, reference: state.results[position] };
        state.removed = [...state.removed, removed];
        state.results = state.results.toSpliced(position, 1);
        return route.fulfill({ json: { removed: true, total_refs: state.results.length, removed_reference: removed } });
      }
      case '/api/history/481/references/uid:synthetic-0/restore': {
        expect(route.request().method()).toBe('POST');
        const restored = state.removed.find(item => item.reference.ref_uid === 'synthetic-0');
        state.removed = state.removed.filter(item => item !== restored);
        state.results = state.results.toSpliced(restored.position, 0, restored.reference);
        return route.fulfill({ json: { ...restored, total_refs: state.results.length } });
      }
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
}

test('BibTeX bibliography alone shows no in-text usage or excerpts', async ({ page }) => {
  await openSynthetic(page, 1440, { bib: true });
  const card = page.getByRole('article', { name: /^Baseline method/ });
  await expect(card).toBeVisible();
  await expect(card.getByText(/Used .+ in this paper/i)).toHaveCount(0);
  await expect(page.getByRole('list', { name: /In-text citations of reference/ })).toHaveCount(0);
});

test('shows a static removed excerpt and restores separately at 390px', async ({ page }) => {
  await openSynthetic(page, 390);
  const paper = page.getByRole('region', { name: 'Document' });
  const side = page.getByRole('complementary', { name: 'References overview' });
  const grid = side.getByRole('list', { name: 'References by status' });
  const excerpt = paper.getByRole('list', { name: 'In-text citations of removed reference 1' });
  const removedTile = grid.getByRole('img', { name: 'Reference 1: Baseline method — removed' });

  await paper.getByRole('button', { name: 'Remove reference' }).click();
  await page.getByRole('dialog', { name: 'Remove reference [1]?' }).getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(removedTile).toBeVisible();
  await expect(excerpt).toHaveCount(0);
  const show = side.getByRole('button', { name: 'Show reference [1] in document' });
  const restore = side.getByRole('button', { name: 'Restore reference [1]' });
  await expect(show).not.toBeVisible();
  await side.getByText('Removed references (1)', { exact: true }).click();
  await expect(restore).toBeVisible();
  await show.click();
  await expect(show).toHaveAttribute('aria-pressed', 'true');
  await expect(removedTile).toBeVisible();
  await expect(excerpt).toBeInViewport();
  const passage = excerpt.getByRole('listitem');
  await expect(passage).toHaveText(shared);
  await expect(passage).toHaveCSS('color', 'rgb(82, 82, 82)');
  await expect(passage.locator('span.sv-chip--removed')).toHaveText('[1]');
  await expect(excerpt.getByRole('button')).toHaveCount(0);
  await expect(paper.getByRole('button', { name: 'Open reference 1' })).toHaveCount(0);

  await restore.click();
  await expect(grid.getByRole('button', { name: /^Reference 1: Baseline method/ })).toBeVisible();
  await expect(excerpt).toHaveCount(0);
});

// Scroll the pane so the button sits at `offset` px below the pane's top edge.
const placeInPane = (button, offset) => button.evaluate((node, y) => {
  const pane = node.closest('main');
  pane.scrollTop += node.getBoundingClientRect().top - pane.getBoundingClientRect().top - y;
}, offset);

for (const width of [1440, 390]) {
  test('first selection without a selection and closing keep the clicked row in place at ' + width + 'px', async ({ page }) => {
    await openSynthetic(page, width);
    const paper = page.getByRole('region', { name: 'Document' });
    const main = page.getByRole('main', { name: 'SourceVerifier check workspace' });
    const fallback = paper.locator(':scope > .sv-paper__body');
    await main.getByRole('article', { name: /^Baseline method/ }).getByRole('button', { name: 'Close reference card' }).click();
    await expect(fallback).toHaveCount(0);
    const row = paper.getByRole('button', { name: /^\[37\].*Longitudinal comparison/ });
    await placeInPane(row, 300);
    const before = (await row.boundingBox()).y;
    await row.click();
    await expect(row).toHaveAttribute('aria-pressed', 'true');
    await expect(fallback).toHaveCount(0);
    await expect.poll(async () => Math.abs((await row.boundingBox()).y - before)).toBeLessThan(3);
    const close = main.getByRole('article', { name: 'Longitudinal comparison' }).getByRole('button', { name: 'Close reference card' });
    // At 390px the citing passages sit between the row and its card, so the close button can start
    // below the fold. Reveal it first: the click's own scroll is not part of what closing must keep.
    await close.scrollIntoViewIfNeeded();
    const atClose = (await row.boundingBox()).y;
    await close.click();
    await expect(row).toHaveAttribute('aria-pressed', 'false');
    await expect(fallback).toHaveCount(0);
    await expect(row).toBeFocused();
    // [37] is near the end of the list. At 390px closing removes the inline passages and card below
    // it, so the pane may run out of content and clamp at its bottom; the row can then only move
    // down by that shortfall. Otherwise (and always at 1440px) it stays put.
    const kept = () => row.evaluate((node, y) => {
      const pane = node.closest('main');
      const dy = node.getBoundingClientRect().top - y;
      if (Math.abs(dy) < 3) return 'kept';
      const atBottom = pane.scrollTop >= pane.scrollHeight - pane.clientHeight - 1;
      return atBottom && dy > 0 ? 'clamped' : 'moved ' + Math.round(dy);
    }, atClose);
    const allowed = width === 1440 ? /^kept$/ : /^(kept|clamped)$/;
    await expect.poll(kept).toMatch(allowed);
    // Neither the restore nor a late native anchoring correction moves it afterwards.
    const settled = await kept();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    expect(await kept()).toBe(settled);
    await expect(row).toBeInViewport();
  });

  test('reference provenance and context switching at ' + width + 'px', async ({ page }) => {
    await openSynthetic(page, width);
    const paper = page.getByRole('region', { name: 'Document' });
    const main = page.getByRole('main', { name: 'SourceVerifier check workspace' });
    const excerpt = main.locator('.sv-paper__body');
    const side = page.getByRole('complementary', { name: 'References overview' });
    const grid = side.getByRole('list', { name: 'References by status' });
    const baseline = grid.getByRole('button', { name: /^Reference 1: Baseline/ });
    const high = grid.getByRole('button', { name: /^Reference 36: High-resolution/ });
    const later = grid.getByRole('button', { name: /^Reference 37: Longitudinal/ });
    const archival = grid.getByRole('button', { name: /^Reference 36: Archive/ });

    // The automatic opening shows the first reference in its details slot.
    await expect(excerpt.getByRole('list', { name: 'In-text citations of reference 1' })).toBeVisible();
    await expect(excerpt.getByRole('listitem')).toHaveCount(1);
    await side.getByRole('button', { name: /^Warning/ }).click();
    await expect(baseline).toBeDisabled();
    await expect(excerpt).toHaveCount(0);
    await side.getByRole('button', { name: 'Show all' }).click();

    await baseline.click();
    await expect(excerpt.getByRole('list', { name: 'In-text citations of reference 1' })).toBeInViewport();
    await high.click();
    await expect(excerpt.getByRole('list', { name: 'In-text citations of reference 36' })).toBeInViewport();
    await expect(excerpt.getByText('The baseline and the high-resolution method agree', { exact: false })).toHaveCount(1);
    await high.focus();
    await high.press('Enter');
    await expect(high).toBeFocused();
    await expect(high).toHaveAttribute('aria-pressed', 'true');
    await expect(archival).toHaveAttribute('aria-pressed', 'false');
    await expect(page.getByRole('article', { name: /^High-resolution method/ })).toBeVisible();

    // Six occurrences: four first, the rest on demand, back to four after a switch.
    const deepEntry = paper.getByRole('button', { name: /^\[37\].*Longitudinal comparison/ });
    await expect(deepEntry).not.toBeInViewport();
    // Desktop: room above the row for the passages stacked over the card.
    await placeInPane(deepEntry, width === 390 ? 300 : 600);
    await deepEntry.focus();
    const before = (await deepEntry.boundingBox()).y;
    await deepEntry.press('Enter');
    await expect(deepEntry).toBeFocused();
    await expect(deepEntry).toHaveAttribute('aria-pressed', 'true');
    await expect(deepEntry).toBeInViewport();
    await expect.poll(async () => Math.abs((await deepEntry.boundingBox()).y - before)).toBeLessThan(3);
    const deepCard = main.getByRole('article', { name: 'Longitudinal comparison' });
    const deepContext = main.getByRole('list', { name: 'In-text citations of reference 37' });
    const slot = width === 390 ? paper.locator('.sv-entry.is-selected > .sv-detail-slot') : main.locator('.sv-canvas__aside > .sv-detail-slot');
    await expect(slot.locator('.sv-paper__body + article')).toHaveCount(1);
    await expect(deepContext.getByRole('listitem').first()).toBeInViewport();
    const [contextBox, cardBox] = await Promise.all([deepContext.boundingBox(), deepCard.boundingBox()]);
    expect(contextBox.y + contextBox.height).toBeLessThan(cardBox.y);
    if (width === 390) {
      expect(contextBox.y).toBeGreaterThan(before);
      await expect(main.getByRole('dialog')).toHaveCount(0);
    } else {
      await expect(main.getByRole('separator', { name: 'Resize document and change card' })).toBeVisible();
      await expect(paper.locator('.sv-paper__body')).toHaveCount(0);
    }
    await expect(excerpt).toHaveCount(1);
    await expect(deepCard.getByRole('button', { name: /citing passage/ })).toHaveCount(0);
    await expect(excerpt.getByRole('listitem')).toHaveCount(4);
    await expect(excerpt.getByRole('listitem').first()).toContainText('Drift was a concern in early surveys. A later comparison [37] finds no drift. The trend therefore holds.');
    await excerpt.getByRole('button', { name: 'Show more (2)' }).click();
    await expect(excerpt.getByRole('listitem')).toHaveCount(6);
    await expect(excerpt.getByRole('listitem').nth(4)).toBeFocused();
    if (width === 1440) {
      // Long passages (> 230px) sit above the card; the connector still meets the card at the row.
      const connector = main.locator('.sv-canvas__aside > .sv-connector');
      await expect.poll(async () => (await deepContext.boundingBox()).height).toBeGreaterThan(230);
      await expect.poll(async () => {
        const [line, cardBox, rowBox] = await Promise.all([connector.boundingBox(), deepCard.boundingBox(), deepEntry.boundingBox()]);
        return line.y >= cardBox.y + 20 && line.y <= cardBox.y + cardBox.height && Math.abs(line.y - (rowBox.y + rowBox.height / 2)) < 2;
      }).toBe(true);
      await expect(deepEntry).toBeInViewport();
      await expect(deepCard).toBeInViewport();
    }
    await high.click();
    await expect(excerpt.getByRole('listitem')).toHaveCount(1);
    await later.click();
    await expect(excerpt.getByRole('listitem')).toHaveCount(4);
    for (const colorScheme of ['light', 'dark']) {
      await page.emulateMedia({ colorScheme });
      if (colorScheme === 'dark') await expect(page.locator('html')).toHaveClass(/\bdark\b/);
      else await expect(page.locator('html')).not.toHaveClass(/\bdark\b/);
      const { violations } = await new AxeBuilder({ page }).include('.sv-detail')
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
      expect(violations.filter(({ impact }) => impact === 'serious' || impact === 'critical'), colorScheme).toEqual([]);
    }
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
    await expect(excerpt).toHaveCount(0);
    await unnumbered.click();
    await expect(excerpt.getByRole('button', { name: 'Open position 2' })).toHaveCount(0);
    await expect(excerpt.getByText('An independent check confirms the measured trend.')).toBeInViewport();
    await side.getByRole('button', { name: /^Warning/ }).click();
    await expect(paper.getByText('Showing 7 of 33 references')).toBeVisible();
    await paper.getByRole('button', { name: 'Remove reference' }).click();
    const removeDialog = page.getByRole('dialog', { name: 'Remove reference [2]?' });
    const remove = removeDialog.getByRole('button', { name: 'Remove', exact: true });
    await page.evaluate(() => document.fonts.ready);
    await expectUnclippedButtonLabel(remove, 'Remove');
    // Optimistic removal immediately unmounts the selected reference's dialog.
    await remove.click();
    await expect(side.getByRole('heading', { name: '32 references · 1 removed' })).toBeVisible();
    await expect(grid.getByRole('img', { name: 'Reference 2 (list position): Independent check — removed' })).toHaveText('[2]');
    await expect(grid.getByRole('button', { name: /^Reference 2 \(list position\): Supplementary record/ })).toHaveText('[2]');
    // Removing the selected reference closes its context without picking another one.
    await expect(excerpt).toHaveCount(0);
    await expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  });
}
