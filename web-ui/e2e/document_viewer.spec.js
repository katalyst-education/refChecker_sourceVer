import { expect, test } from '@playwright/test';

// A self-contained, wide one-page PDF. No paper fixture, backend or external font request.
function syntheticPdf(texts) {
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [' + texts.map((_, i) => (4 + 2 * i) + ' 0 R').join(' ') + '] /Count ' + texts.length + ' >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ...texts.flatMap((text, i) => {
      const content = 'BT /F1 24 Tf 30 550 Td (' + text + ') Tj ET';
      return [
        '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1100 600] /Resources << /Font << /F1 3 0 R >> >> /Contents ' + (5 + 2 * i) + ' 0 R >>',
        '<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream',
      ];
    }),
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = objects.map((body, i) => {
    const offset = pdf.length;
    pdf += (i + 1) + ' 0 obj\n' + body + '\nendobj\n';
    return String(offset).padStart(10, '0') + ' 00000 n \n';
  });
  const xref = pdf.length;
  const size = objects.length + 1;
  pdf += 'xref\n0 ' + size + '\n0000000000 65535 f \n' + offsets.join('');
  return Buffer.from(pdf + 'trailer\n<< /Size ' + size + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n');
}

async function mockCheck(page, check, pdf, mutate) {
  await page.route('**/api/**', route => {
    const path = decodeURIComponent(new URL(route.request().url()).pathname);
    const mutation = mutate?.(route, path);
    if (mutation) return mutation;
    switch (path) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/history': return route.fulfill({ json: [{ ...check, results: undefined }] });
      case '/api/history/' + check.id: return route.fulfill({ json: check });
      case '/api/paper-pdf/' + check.id: return pdf(route);
      case '/api/history/' + check.id + '/reextract-errors': return route.fulfill({ json: { operations: [] } });
      case '/api/llm-configs': return route.fulfill({ json: [] });
      default: return route.fulfill({ status: 404, json: {} });
    }
  });
}

async function openCheck(page, title) {
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
  await page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: title, exact: true }).click();
}

async function openOriginal(page) {
  await page.getByRole('button', { name: 'More views' }).click();
  await page.getByText('Original document', { exact: true }).click();
}

test('bibliography paper grows on desktop without shifting when a reference opens', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const check = { id: 488, paper_title: 'Synthetic bibliography layout', paper_source: 'layout.docx', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: 1, results: [{
      ref_uid: 'layout-ref', entry_number: 1, title: 'Synthetic layout reference', status: 'warning',
      warnings: [{ warning_type: 'year' }], citation_context: 'A synthetic citation [1].',
    }] };
  await mockCheck(page, check);
  await page.goto('/');
  await openCheck(page, check.paper_title);
  const paper = page.getByRole('region', { name: 'Document' });
  const legend = page.getByRole('complementary', { name: 'References overview' });
  const entry = paper.getByRole('button', { name: /^\[1\].*Synthetic layout reference/ });
  const card = page.getByRole('article', { name: 'Synthetic layout reference' });
  const box = async locator => {
    await expect(locator).toBeVisible();
    return locator.boundingBox();
  };
  const checkOverflow = async () => {
    for (const locator of [page.locator('html'), page.locator('main'), paper, legend, card]) {
      expect(await locator.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
    }
  };

  const widths = [];
  for (const width of [1440, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    const before = await box(paper);
    const legendBefore = await box(legend);
    await entry.click();
    const selected = await box(paper);
    const correction = await box(card);
    const legendAfter = await box(legend);
    for (const [after, initial] of [[selected, before], [legendAfter, legendBefore]]) {
      expect(after.width).toBeCloseTo(initial.width, 0);
      expect(after.x).toBeCloseTo(initial.x, 0);
    }
    expect(correction.width).toBeGreaterThanOrEqual(300);
    expect(correction.x).toBeGreaterThanOrEqual(selected.x + selected.width);
    expect(correction.x + correction.width).toBeLessThanOrEqual(legendAfter.x);
    await checkOverflow();
    widths.push({ viewport: width, paper: selected.width, card: correction.width, legend: legendAfter.width });
    await card.getByRole('button', { name: 'Close reference card' }).click();
    await expect(card).toHaveCount(0);
  }
  expect(widths[1].paper - widths[0].paper).toBeGreaterThan(300);

  await page.setViewportSize({ width: 390, height: 850 });
  const narrow = await box(paper);
  const narrowLegend = await box(legend);
  expect(narrowLegend.y).toBeGreaterThanOrEqual(narrow.y + narrow.height);
  await entry.click();
  await expect(paper.getByRole('article', { name: 'Synthetic layout reference' })).toBeVisible();
  const selected = await box(paper);
  const correction = await box(card);
  const legendAfter = await box(legend);
  expect(selected.width).toBeCloseTo(narrow.width, 0);
  expect(legendAfter.width).toBeCloseTo(narrowLegend.width, 0);
  expect(correction.x).toBeGreaterThanOrEqual(selected.x);
  expect(correction.x + correction.width).toBeLessThanOrEqual(selected.x + selected.width);
  expect(legendAfter.y).toBeGreaterThanOrEqual(selected.y + selected.height);
  await checkOverflow();
  widths.push({ viewport: 390, paper: selected.width, card: correction.width, legend: legendAfter.width });
  console.log('Bibliography widths (px):', JSON.stringify(widths));
});

test('original PDF fits its pane while the viewport shrinks and grows', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const ref = { ref_uid: 'wide-ref', entry_number: 1, title: 'Synthetic reference', status: 'verified',
    citation_context: 'Synthetic wide document' };
  const check = { id: 482, paper_title: 'Synthetic wide check', paper_source: 'wide.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: 1, results: [ref] };
  await mockCheck(page, check, route => route.fulfill({ contentType: 'application/pdf', body: syntheticPdf(['Synthetic wide document']) }));
  await page.goto('/');
  await openCheck(page, check.paper_title);
  await openOriginal(page);
  const viewer = page.getByRole('region', { name: 'Passages in document' });
  const canvas = viewer.locator('canvas');
  const geometry = () => canvas.evaluate(el => {
    const scroll = el.parentElement.parentElement.parentElement;
    const css = getComputedStyle(scroll);
    return { page: el.getBoundingClientRect().width, pane: scroll.clientWidth,
      content: scroll.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight), overflow: scroll.scrollWidth - scroll.clientWidth };
  });
  const expectFit = () => expect.poll(async () => {
    const { page: pdfWidth, content, overflow } = await geometry();
    return pdfWidth >= content - 10 && pdfWidth <= content && overflow <= 1;
  }).toBe(true);
  await expectFit();
  const desktop = await geometry();
  for (const width of [1920, 1050, 320, 1440]) {
    await page.setViewportSize({ width, height: 850 });
    await expectFit();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    if (width === 1920) {
      const wide = await geometry();
      expect(wide.pane).toBeGreaterThan(desktop.pane);
      expect(wide.page).toBeGreaterThan(desktop.page);
      console.log('Original PDF widths (px):', JSON.stringify({ 1440: desktop, 1920: wide }));
    }
    if (width === 320) {
      expect((await geometry()).page).toBeLessThan(desktop.page);
      await viewer.getByRole('button', { name: /Find/ }).click();
      await expect(viewer.getByRole('button', { name: 'Close (Esc)' })).toBeInViewport();
      await expect(viewer.getByRole('button', { name: 'Zoom in (+)' })).toBeInViewport();
    }
  }
  await expect.poll(async () => (await geometry()).page).toBeCloseTo(desktop.page, 0);
});


test('deep map selection reveals its bibliography entry, including repeated selection', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const results = Array.from({ length: 95 }, (_, i) => ({ ref_uid: 'deep-' + i, entry_number: i + 1,
    title: 'Synthetic reference ' + (i + 1), status: 'warning', warnings: [{ warning_type: 'year' }],
    citation_context: 'This is a distinct synthetic passage [' + (i + 1) + '].' }));
  const check = { id: 483, paper_title: 'Synthetic deep check', paper_source: 'deep.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: results.length, results };
  await mockCheck(page, check);
  await page.goto('/');
  await openCheck(page, check.paper_title);
  const paper = page.getByRole('region', { name: 'Document' });
  const grid = page.getByRole('list', { name: 'References by status' });
  const target = paper.getByRole('button', { name: /^\[84\].*Synthetic reference 84/ });
  const cell = grid.getByRole('button', { name: /^Reference 84:/ });
  await grid.getByRole('button', { name: /^Reference 1:/ }).click();
  await cell.click();
  await expect(target).toBeInViewport();
  await expect(target).toHaveAttribute('aria-pressed', 'true');
  await expect(paper.getByRole('heading', { name: 'References', exact: true })).not.toBeInViewport();
  // Scroll away while retaining the same selected row, then click it again.
  await paper.getByRole('heading', { name: 'References', exact: true }).scrollIntoViewIfNeeded();
  await expect(target).not.toBeInViewport();
  await cell.click();
  await expect(target).toBeInViewport();
});

test('new PDF focus events land after delayed rendering, with A to B to B focus', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const texts = ['First synthetic passage', 'Uncited synthetic page', 'Deep synthetic passage', 'Final synthetic page'];
  const results = [0, 2].map((pos, i) => ({ ref_uid: 'pdf-' + i, entry_number: i + 1,
    title: 'Synthetic PDF reference ' + i, status: 'verified', citation_context: texts[pos] }));
  const check = { id: 484, paper_title: 'Synthetic PDF race check', paper_source: 'deep.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: results.length, results };
  let allowPdf;
  await mockCheck(page, check, async route => {
    await new Promise(resolve => { allowPdf = resolve; });
    await route.fulfill({ contentType: 'application/pdf', body: syntheticPdf(texts) });
  });
  await page.goto('/');
  for (let attempt = 0; attempt < 2; attempt++) {
    await openCheck(page, check.paper_title);
    await openOriginal(page);
    const viewer = page.getByRole('region', { name: 'Passages in document' });
    const raster = page.getByRole('group', { name: 'Reference status raster' });
    const cellA = raster.getByRole('button', { name: /^Reference 1:/ });
    const cellB = raster.getByRole('button', { name: /^Reference 2:/ });
    const markA = viewer.locator('[data-span="0"]').first();
    const markB = viewer.locator('[data-span="1"]').first();
    await cellA.click();
    if (attempt === 1) await cellB.click();
    await expect.poll(() => typeof allowPdf).toBe('function');
    allowPdf();
    allowPdf = undefined;
    if (attempt === 0) {
      await expect(markA).toBeInViewport();
      await cellB.click();
    }
    await expect(markB).toBeInViewport();
    await expect(markA).not.toBeInViewport();
    await cellB.click();
    await expect(markB).toBeInViewport();
    if (attempt === 0) await page.reload();
  }
});

test('reselecting a visible bibliography entry does not scroll to a nearby offscreen excerpt', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const results = Array.from({ length: 40 }, (_, i) => ({ ref_uid: 'near-' + i, entry_number: i + 1,
    title: 'Nearby synthetic reference ' + (i + 1), status: 'warning', warnings: [{ warning_type: 'year' }],
    citation_context: 'Synthetic excerpt for citation [' + (i + 1) + '].' }));
  const check = { id: 486, paper_title: 'Nearby excerpt check', paper_source: 'near.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: results.length, results };
  await mockCheck(page, check);
  await page.goto('/');
  await openCheck(page, check.paper_title);
  const paper = page.getByRole('region', { name: 'Document' });
  const cell = page.getByRole('list', { name: 'References by status' }).getByRole('button', { name: /^Reference 7:/ });
  const excerpt = paper.getByRole('button', { name: 'Open reference 7', exact: true });
  const entry = paper.getByRole('button', { name: /^\[7\].*Nearby synthetic reference 7/ });
  await cell.click();
  await expect(excerpt).toBeInViewport();
  const main = page.locator('main');
  await main.evaluate(el => {
    const excerpt = el.querySelector('.sv-paper__body [aria-label="Open reference 7"]').parentElement;
    el.scrollTop += excerpt.getBoundingClientRect().bottom - el.getBoundingClientRect().top + 8;
  });
  await expect(excerpt).not.toBeInViewport();
  await expect(entry).toBeInViewport();
  expect(await entry.evaluate(el => {
    const excerpt = document.querySelector('.sv-paper__body [aria-label="Open reference 7"]').parentElement;
    return Math.abs(el.getBoundingClientRect().top - excerpt.getBoundingClientRect().top) < el.closest('main').clientHeight;
  })).toBe(true);
  const scrollTop = await main.evaluate(el => el.scrollTop);
  await cell.click();
  await expect(entry).toBeInViewport();
  await expect(excerpt).not.toBeInViewport();
  expect(await main.evaluate(el => el.scrollTop)).toBe(scrollTop);
});

test('a running check cannot remove or restore bibliography entries', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const ref = { ref_uid: 'active', index: 1, entry_number: 1, title: 'Active source', status: 'verified' };
  const check = { id: 487, paper_title: 'Running bibliography', paper_source: 'running.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'in_progress', total_refs: 3, processed_refs: 1, results: [ref],
    removed_references: [{ position: 1, reference: { ref_uid: 'removed', entry_number: 2, title: 'Earlier removal' } }] };
  await mockCheck(page, check);
  await page.goto('/');
  await openCheck(page, check.paper_title);
  const map = page.getByRole('complementary', { name: 'References overview' });
  await map.getByRole('button', { name: /^Reference 1: Active source/ }).click();
  await expect(page.getByRole('region', { name: 'Document' }).getByRole('button', { name: 'Remove reference' })).toHaveCount(0);
  await map.getByText('Removed references (1)', { exact: true }).click();
  await expect(map.getByRole('button', { name: 'Restore reference [2]' })).toBeDisabled();
  await page.getByRole('button', { name: 'More views' }).click();
  await page.getByText('Classic reference list', { exact: true }).click();
  const classic = page.getByRole('region', { name: 'Classic reference list' });
  await expect(classic.getByRole('button', { name: 'Remove', exact: true })).toBeDisabled();
  await expect(classic.getByRole('button', { name: /Earlier removal/ })).toBeDisabled();
});

test('reference map distinguishes returned results, list filters and reported total', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const results = Array.from({ length: 196 }, (_, i) => ({ ref_uid: 'map-' + i, entry_number: i === 6 ? 36 : 100 + i,
    title: 'Synthetic map reference ' + (i + 1), status: i < 12 ? 'warning' : 'verified',
    warnings: i < 12 ? [{ warning_type: 'year' }] : [], ...(i < 6 && { review_list: 'sample' }) }));
  results[6].extraction_provenance = { entry_number: 36 };
  results[6].citation_contexts = [{ sentence: 'The extracted example [36] remains cited.', marker: '[36]' }];
  const check = { id: 485, paper_title: 'Synthetic map counts', paper_source: 'map.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: 262, processed_refs: 196, results,
    reference_lists: [{ id: 'sample', name: 'Sample list' }] };
  const path = '/api/history/485/references/uid:map-6';
  await mockCheck(page, check, undefined, (route, url) => {
    if (url === path) {
      expect(route.request().method()).toBe('DELETE');
      const removed = { position: 6, reference: results[6] };
      check.results = results.filter(ref => ref.ref_uid !== 'map-6');
      check.processed_refs = 195;
      check.removed_references = [removed];
      return route.fulfill({ json: { removed: true, total_refs: 195, removed_reference: removed } });
    }
    if (url === '/api/references/seen/remove') return route.fulfill({ json: { removed: false } });
    if (url === path + '/restore') {
      expect(route.request().method()).toBe('POST');
      expect(route.request().postData()).toBeNull();
      Object.assign(check, { results, processed_refs: 196, removed_references: [] });
      return route.fulfill({ json: { reference: results[6], position: 6, total_refs: 196 } });
    }
  });
  await page.goto('/');
  await openCheck(page, check.paper_title);
  const map = page.getByRole('complementary', { name: 'References overview' });
  const grid = map.getByRole('list', { name: 'References by status', exact: true });
  await expect(map.getByRole('heading', { name: '196 of 262 references available' })).toBeVisible();
  await expect(grid.getByRole('button')).toHaveCount(196);
  await map.getByRole('button', { name: /^Warning/ }).click();
  await expect(map.getByText('12 of 196 available references match the status filter')).toBeVisible();
  await expect(grid.getByRole('button')).toHaveCount(196);
  await expect(grid.locator('button:enabled')).toHaveCount(12);
  await map.getByRole('button', { name: 'Show all' }).click();
  await page.getByRole('tab', { name: /^Sample list/ }).click();
  await expect(map.getByText('6 of 196 available references are in this list')).toBeVisible();
  await expect(grid.getByRole('button')).toHaveCount(196);
  await expect(grid.locator('button:enabled')).toHaveCount(6);
  await page.getByRole('tab', { name: /^References/ }).click();
  const original = grid.getByRole('button', { name: 'Reference 36: Synthetic map reference 7 — Warning', exact: true });
  await original.click();
  const paper = page.getByRole('region', { name: 'Document' });
  await paper.getByRole('button', { name: 'Remove reference' }).click();
  const detailReload = page.waitForResponse(response => new URL(response.url()).pathname === '/api/history/485');
  await page.getByRole('dialog', { name: 'Remove reference [36]?' }).getByRole('button', { name: 'Remove' }).click();
  await detailReload;
  const heading = map.getByRole('heading', { name: '195 of 262 references available · 1 removed' });
  await expect(heading).toBeVisible();
  await page.locator('.sv-title').getByRole('button', { name: 'Recent checks' }).click();
  await openCheck(page, check.paper_title);
  await expect(heading).toBeVisible();
  await expect(grid.getByRole('button')).toHaveCount(195);
  await expect(grid.getByRole('img', { name: 'Reference 36: Synthetic map reference 7 — removed' })).toHaveText('[36]');
  await map.getByText('Removed references (1)', { exact: true }).click();
  await map.getByRole('button', { name: 'Restore reference [36]' }).click();
  await expect(map.getByRole('heading', { name: '196 of 262 references available' })).toBeVisible();
  await original.click();
  await expect(paper.getByText('The extracted example', { exact: false })).toBeVisible();
});
